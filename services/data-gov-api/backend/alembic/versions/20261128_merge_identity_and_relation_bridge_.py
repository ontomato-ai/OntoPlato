"""merge identity and relation bridge migrations

Revision ID: 20261129_relation_identity
Revises: 20261128_identity_migrations, 20261128b_bridge_confirmer
Create Date: 2026-11-28 16:11:46.186644+00:00
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers
revision = '20261129_relation_identity'
down_revision = ('20261128_identity_migrations', '20261128b_bridge_confirmer')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
