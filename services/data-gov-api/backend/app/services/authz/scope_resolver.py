"""作用域解析工具"""

from app.exceptions import BadRequestException
from app.services.authz.constants import SYSTEM_SCOPE, PROJECT_SCOPE, DOMAIN_SCOPE


def normalize_scope(scope_type: str | None, scope_id: int | None) -> tuple[str, int | None]:
    """规范化作用域输入"""
    if not scope_type:
        return SYSTEM_SCOPE, None
    if scope_type not in {SYSTEM_SCOPE, PROJECT_SCOPE, DOMAIN_SCOPE}:
        raise BadRequestException(f"不支持的作用域类型: {scope_type}")
    if scope_type == SYSTEM_SCOPE:
        return SYSTEM_SCOPE, None
    if scope_id is None:
        raise BadRequestException(f"{scope_type} 作用域必须提供 scope_id")
    return scope_type, int(scope_id)


def build_domain_key(scope_type: str | None, scope_id: int | None) -> str:
    """转换为 Casbin domain 字符串"""
    scope_type, scope_id = normalize_scope(scope_type, scope_id)
    if scope_type == SYSTEM_SCOPE:
        return SYSTEM_SCOPE
    return f"{scope_type}:{scope_id}"
