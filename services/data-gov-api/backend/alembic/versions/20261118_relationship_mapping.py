"""关系物理绑定独立于业务定义与生成规则。"""
from alembic import op
import sqlalchemy as sa

revision = '20261118_relationship_mapping'
down_revision = '20261117_object_relationship_definition'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ontology_relationships', sa.Column('relationship_mapping', sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")))


def downgrade():
    op.drop_column('ontology_relationships', 'relationship_mapping')
