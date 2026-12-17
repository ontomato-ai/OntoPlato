"""对象级关系定义独立于来源执行规则。"""
from alembic import op
import sqlalchemy as sa

revision = '20261117_object_relationship_definition'
down_revision = '20261114_source_typed_values'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ontology_relationships', sa.Column('relationship_definition', sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")))


def downgrade():
    op.drop_column('ontology_relationships', 'relationship_definition')
