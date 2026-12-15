"""数据接入统一复用平台项目访问权限。"""
from app.services.authz.project_access import verify_project_access

__all__ = ["verify_project_access"]
