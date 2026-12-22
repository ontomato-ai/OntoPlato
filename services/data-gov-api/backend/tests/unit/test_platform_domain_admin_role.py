"""Role mapping for platform domain administrators in the governance session bridge."""

from app.api.platform_bridge import (
    ADMIN_ROLE,
    DEFAULT_ROLE,
    DOMAIN_ADMIN_ROLE,
    _platform_role_code,
)


def test_domain_admin_maps_only_to_project_scoped_admin():
    assert _platform_role_code({"platformAdmin": False, "domainAdmin": True}, domain_admin=True) == DOMAIN_ADMIN_ROLE
    assert _platform_role_code({"platformAdmin": False, "domainAdmin": False}, domain_admin=False) == DEFAULT_ROLE


def test_global_platform_admin_is_not_weakened_by_domain_role():
    assert _platform_role_code({"platformAdmin": True, "domainAdmin": True}, domain_admin=True) == ADMIN_ROLE
    assert _platform_role_code({"platformAdmin": True, "domainAdmin": False}, domain_admin=False) == ADMIN_ROLE


def test_domain_admin_requires_explicit_resolved_flag_and_boolean_claims():
    assert _platform_role_code({"domainAdmin": "true"}, domain_admin=False) == DEFAULT_ROLE
    assert _platform_role_code({"platformAdmin": "true"}, domain_admin=False) == DEFAULT_ROLE
