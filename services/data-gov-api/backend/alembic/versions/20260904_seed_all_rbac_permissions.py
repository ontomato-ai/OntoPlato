"""Seed the complete RBAC permission and role baseline into the migration graph.

The ontology project permissions (``ontology.*``) and ``project.create`` were
added to ``_DEFAULT_PERMISSIONS`` after the initial 2026-06-05 seed but were
only written by the runtime bootstrap seed (``_seed_rbac``), never by an Alembic
migration.  A deployment that upgraded with ``alembic upgrade head`` alone
therefore kept a ``permissions`` table missing those rows, and the first
``require_permission("ontology.view")`` check failed with "未定义权限:
ontology.view".

Rather than seed the handful of known-missing rows one migration at a time,
this migration replays the *entire* ``_DEFAULT_PERMISSIONS`` and
``_DEFAULT_ROLES`` baseline (idempotent, mirroring ``_seed_rbac``) so every
permission code and built-in role grant that the current code contract expects
is guaranteed to exist after ``alembic upgrade head``.

Revision ID: 20260904_seed_all_rbac_permissions
Revises: 20260904_repair_missing_index_coverage
Create Date: 2026-09-04
"""

import sqlalchemy as sa
from alembic import op

from app.database import _DEFAULT_PERMISSIONS, _DEFAULT_ROLES

revision = "20260904_seed_all_rbac_permissions"
down_revision = "20260904_repair_missing_index_coverage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for perm in _DEFAULT_PERMISSIONS:
        op.execute(
            sa.text(
                """
                INSERT INTO permissions
                    (code, name, module, resource_type, action, scope_level, is_active, created_at)
                VALUES
                    (:code, :name, :module, :resource_type, :action, :scope_level, true, CURRENT_TIMESTAMP)
                ON CONFLICT (code) DO UPDATE SET
                    name = EXCLUDED.name,
                    module = EXCLUDED.module,
                    resource_type = EXCLUDED.resource_type,
                    action = EXCLUDED.action,
                    scope_level = EXCLUDED.scope_level,
                    is_active = true
                """
            ).bindparams(**perm)
        )

    for role in _DEFAULT_ROLES:
        op.execute(
            sa.text(
                """
                INSERT INTO roles
                    (code, name, description, level, is_system, is_builtin, is_active, created_at, updated_at)
                VALUES
                    (:code, :name, :description, :level, :is_system, :is_builtin, true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT (code) DO UPDATE SET
                    name = EXCLUDED.name,
                    description = EXCLUDED.description,
                    level = EXCLUDED.level,
                    is_system = EXCLUDED.is_system,
                    is_builtin = EXCLUDED.is_builtin,
                    is_active = true,
                    updated_at = CURRENT_TIMESTAMP
                """
            ).bindparams(
                code=role["code"],
                name=role["name"],
                description=role["description"],
                level=role["level"],
                is_system=role["is_system"],
                is_builtin=role["is_builtin"],
            )
        )
        for perm_code in role["perm_codes"]:
            op.execute(
                sa.text(
                    """
                    INSERT INTO role_permissions (role_id, permission_id, created_at)
                    SELECT roles.id, permissions.id, CURRENT_TIMESTAMP
                    FROM roles, permissions
                    WHERE roles.code = :role_code AND permissions.code = :perm_code
                    ON CONFLICT DO NOTHING
                    """
                ).bindparams(role_code=role["code"], perm_code=perm_code)
            )


def downgrade() -> None:
    for role in _DEFAULT_ROLES:
        for perm_code in role["perm_codes"]:
            op.execute(
                sa.text(
                    """
                    DELETE FROM role_permissions
                    WHERE role_id IN (SELECT id FROM roles WHERE code = :role_code)
                      AND permission_id IN (SELECT id FROM permissions WHERE code = :perm_code)
                    """
                ).bindparams(role_code=role["code"], perm_code=perm_code)
            )

    for perm in _DEFAULT_PERMISSIONS:
        op.execute(
            sa.text("DELETE FROM permissions WHERE code = :code").bindparams(code=perm["code"])
        )
