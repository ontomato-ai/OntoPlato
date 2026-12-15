"""Preserve declarations when a confirming account is removed."""
from alembic import op
import sqlalchemy as sa

revision = '20261128b_bridge_confirmer'
down_revision = '20261128_bridge_declaration'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint('relationship_bridge_declarations_confirmed_by_fkey', 'relationship_bridge_declarations', type_='foreignkey')
    op.alter_column('relationship_bridge_declarations', 'confirmed_by', existing_type=sa.Integer(), nullable=True)
    op.create_foreign_key('relationship_bridge_declarations_confirmed_by_fkey', 'relationship_bridge_declarations',
                          'users', ['confirmed_by'], ['id'], ondelete='SET NULL')


def downgrade():
    op.drop_constraint('relationship_bridge_declarations_confirmed_by_fkey', 'relationship_bridge_declarations', type_='foreignkey')
    op.alter_column('relationship_bridge_declarations', 'confirmed_by', existing_type=sa.Integer(), nullable=False)
    op.create_foreign_key('relationship_bridge_declarations_confirmed_by_fkey', 'relationship_bridge_declarations',
                          'users', ['confirmed_by'], ['id'], ondelete='RESTRICT')
