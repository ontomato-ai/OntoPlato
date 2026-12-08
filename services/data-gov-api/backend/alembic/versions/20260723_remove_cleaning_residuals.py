"""remove residual Cleaning permissions

Revision ID: 20260723_remove_cleaning
Revises: 20260723_remove_legacy_mapping_track
Create Date: 2026-07-23 14:20:00.000000
"""

from alembic import op


revision = "20260723_remove_cleaning"
down_revision = "20260723_remove_legacy_mapping_track"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM role_permissions
        WHERE permission_id IN (
            SELECT id FROM permissions WHERE code LIKE 'cleaning.%'
        )
        """
    )
    op.execute("DELETE FROM permissions WHERE code LIKE 'cleaning.%'")


def downgrade() -> None:
    raise RuntimeError(
        "20260723_remove_cleaning is irreversible because Cleaning is not "
        "part of the current product permission model"
    )
