"""认证与授权常量"""

SYSTEM_SCOPE = "system"
PROJECT_SCOPE = "project"
DOMAIN_SCOPE = "domain"

DEFAULT_ACTION = "execute"

ACTIVE_USER_STATUSES = {"pending_initial_password", "active"}

# Older sync-engine routes still name the permissions used by the standalone
# service, while this database seeds the granular release.* permissions. Map
# the legacy names to the canonical grants without creating a second source of
# truth or widening project_viewer beyond its seeded permissions.
LEGACY_PERMISSION_ALIASES = {
    "data_sync.manage": "release.target.manage",
    "data_sync.view": "release.batch.view",
    "data_sync.execute": "release.batch.run",
}


def canonical_permission_code(code: str) -> str:
    key = str(code or "").strip()
    return LEGACY_PERMISSION_ALIASES.get(key, key)


def with_permission_aliases(codes: set[str]) -> set[str]:
    """Expose legacy aliases only when their canonical permission was granted."""
    expanded = set(codes)
    for legacy, canonical in LEGACY_PERMISSION_ALIASES.items():
        if canonical in expanded:
            expanded.add(legacy)
    return expanded
