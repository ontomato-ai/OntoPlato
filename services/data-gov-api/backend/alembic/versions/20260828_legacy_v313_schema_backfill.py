"""Backfill current v3.1.3 schema for the historical plugin-branch head.

Existing deployments that already recorded
``20260828_source_relationship_specs`` never execute that revision again.
This follow-up node is therefore the actual upgrade hook for those databases;
fresh databases simply pass through it because they have no legacy column.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


revision = "20260828_legacy_v313_schema_backfill"
down_revision = "20260828_source_relationship_specs"
branch_labels = None
depends_on = None


def _legacy_specs_migration():
    path = Path(__file__).with_name("20260828_source_relationship_specs.py")
    spec = spec_from_file_location("_legacy_specs_migration", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load the legacy source relationship migration")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    _legacy_specs_migration().upgrade()


def downgrade() -> None:
    _legacy_specs_migration().downgrade()
