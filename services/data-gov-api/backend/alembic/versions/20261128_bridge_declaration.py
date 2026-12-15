"""Persist confirmed relation-specific bridge declarations."""
from alembic import op
import sqlalchemy as sa

revision = '20261128_bridge_declaration'
down_revision = '20261118_relationship_mapping'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('relationship_bridge_declarations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False),
        sa.Column('ontology_id', sa.Integer(), sa.ForeignKey('ontology_models.id', ondelete='CASCADE'), nullable=False),
        sa.Column('relationship_id', sa.Integer(), sa.ForeignKey('ontology_relationships.id', ondelete='CASCADE'), nullable=False),
        sa.Column('confirmed_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('declaration', sa.JSON(), nullable=False),
        sa.UniqueConstraint('relationship_id', name='uq_relationship_bridge_declaration_relation'))


def downgrade():
    op.drop_table('relationship_bridge_declarations')
