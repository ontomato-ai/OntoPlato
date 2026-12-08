"""认证、组织与授权模型"""
from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    ForeignKey,
    JSON,
    Index,
)
from sqlalchemy.orm import relationship
from app.database import Base

SCOPE_SYSTEM = "system"
SCOPE_PROJECT = "project"
SCOPE_DOMAIN = "domain"


class Permission(Base):
    """权限点表"""
    __tablename__ = "permissions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    module = Column(String(50), nullable=False, index=True)
    resource_type = Column(String(50), nullable=True)
    action = Column(String(50), nullable=False, default="execute")
    scope_level = Column(String(20), nullable=False, default=SCOPE_SYSTEM)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)

    roles = relationship("RolePermission", back_populates="permission")

    __table_args__ = (
        Index("idx_permission_module", "module"),
        Index("idx_permission_scope_level", "scope_level"),
    )


class Role(Base):
    """角色表"""
    __tablename__ = "roles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    level = Column(String(20), default=SCOPE_SYSTEM, nullable=False)  # system, project, domain
    is_active = Column(Boolean, default=True)
    is_system = Column(Boolean, default=False)  # 兼容旧字段
    is_builtin = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    permissions = relationship("RolePermission", back_populates="role", cascade="all, delete-orphan")
    user_roles = relationship("UserRole", back_populates="role", cascade="all, delete-orphan")


class UserRole(Base):
    """用户角色关联表，功能授权的最终事实源"""
    __tablename__ = "user_roles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    scope_type = Column(String(20), nullable=False, default=SCOPE_SYSTEM)
    scope_id = Column(Integer, nullable=True)
    granted_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    granted_reason = Column(String(255), nullable=True)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    user = relationship("User", back_populates="user_roles", foreign_keys=[user_id])
    role = relationship("Role", back_populates="user_roles")
    granter = relationship("User", foreign_keys=[granted_by])

    __table_args__ = (
        Index("idx_user_role_unique", "user_id", "role_id", "scope_type", "scope_id", unique=True),
        Index("idx_user_role_scope", "scope_type", "scope_id"),
    )


class RolePermission(Base):
    """角色权限关联表"""
    __tablename__ = "role_permissions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    role_id = Column(Integer, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    permission_id = Column(Integer, ForeignKey("permissions.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, default=datetime.now)

    role = relationship("Role", back_populates="permissions")
    permission = relationship("Permission", back_populates="roles")

    __table_args__ = (
        Index("idx_role_perm_unique", "role_id", "permission_id", unique=True),
    )


class Department(Base):
    """部门表"""
    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False)
    code = Column(String(100), unique=True, nullable=False, index=True)
    parent_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    leader_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    description = Column(Text, nullable=True)
    path = Column(String(500), nullable=True)
    level = Column(Integer, default=0)
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    parent = relationship("Department", remote_side=[id], backref="children")
    leader = relationship("User", foreign_keys=[leader_user_id])
    users = relationship("User", back_populates="department", foreign_keys="User.department_id")

    __table_args__ = (
        Index("idx_dept_parent", "parent_id"),
        Index("idx_dept_path", "path"),
    )


class UserGroup(Base):
    """用户组，支持系统级与项目级批量授权"""
    __tablename__ = "user_groups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False)
    code = Column(String(100), unique=True, nullable=False, index=True)
    description = Column(Text, nullable=True)
    scope_type = Column(String(20), nullable=False, default=SCOPE_SYSTEM)
    scope_id = Column(Integer, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    members = relationship("UserGroupMember", back_populates="group", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_user_group_scope", "scope_type", "scope_id"),
    )


class UserGroupMember(Base):
    """用户组成员"""
    __tablename__ = "user_group_members"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(Integer, ForeignKey("user_groups.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, default=datetime.now)

    group = relationship("UserGroup", back_populates="members")
    user = relationship("User")

    __table_args__ = (
        Index("idx_user_group_member_unique", "group_id", "user_id", unique=True),
    )


class Domain(Base):
    """项目内域模型，可映射本体簇、业务域或资源子集"""
    __tablename__ = "domains"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(200), nullable=False)
    code = Column(String(100), nullable=False)
    resource_type = Column(String(50), nullable=True)
    resource_ref = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    status = Column(String(50), default="draft")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    project = relationship("Project")

    __table_args__ = (
        Index("idx_domain_project_code", "project_id", "code", unique=True),
    )


class AuthEventLog(Base):
    """认证与安全事件日志"""
    __tablename__ = "auth_event_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    event_type = Column(String(50), nullable=False, index=True)
    result = Column(String(20), nullable=False)
    ip_address = Column(String(50), nullable=True)
    user_agent = Column(Text, nullable=True)
    detail_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    user = relationship("User")

    __table_args__ = (
        Index("idx_auth_event_user_created", "user_id", "created_at"),
    )


class SystemSetting(Base):
    """系统设置表"""
    __tablename__ = "system_settings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    key = Column(String(100), unique=True, nullable=False, index=True)
    value = Column(Text, nullable=True)
    value_type = Column(String(20), default="string")  # string, number, boolean, json
    category = Column(String(50), default="general", index=True)  # general, notification, security, email, webhook
    label = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    is_secret = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)


class AuditLog(Base):
    """审计日志表"""
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # 用户 2026-09-30（等保「安全审计」）：**审计日志只追加** —— 删除用户时不能连带抹掉他的审计痕迹，
    # 外键改为 ON DELETE SET NULL（保留记录、仅把 user_id 置空），配合数据库触发器禁止 UPDATE/DELETE。
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action = Column(String(100), nullable=False)
    module = Column(String(50), nullable=True)
    resource_type = Column(String(50), nullable=True)
    resource_id = Column(Integer, nullable=True)
    old_value = Column(JSON, nullable=True)
    new_value = Column(JSON, nullable=True)
    ip_address = Column(String(50), nullable=True)
    user_agent = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    user = relationship("User", back_populates="audit_logs", lazy="selectin")

    __table_args__ = (
        Index("idx_audit_user", "user_id"),
        Index("idx_audit_created", "created_at"),
    )
