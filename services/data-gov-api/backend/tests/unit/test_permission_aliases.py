"""Legacy data_sync permission names must resolve to the seeded release grants."""
from app.services.authz.constants import (
    canonical_permission_code,
    with_permission_aliases,
)


def test_legacy_sync_permissions_map_to_release_permissions():
    assert canonical_permission_code("data_sync.manage") == "release.target.manage"
    assert canonical_permission_code("data_sync.view") == "release.batch.view"
    assert canonical_permission_code("data_sync.execute") == "release.batch.run"
    assert canonical_permission_code("ontology.edit") == "ontology.edit"


def test_snapshot_aliases_only_expand_existing_canonical_grants():
    viewer = with_permission_aliases({"release.batch.view"})
    assert "data_sync.view" in viewer
    assert "data_sync.manage" not in viewer
    assert "data_sync.execute" not in viewer
    admin = with_permission_aliases({"release.target.manage", "release.batch.run"})
    assert {"data_sync.manage", "data_sync.execute"} <= admin
