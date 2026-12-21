"""Add optional V2.0 governance metadata to ontology classes, attributes and relationships."""
from alembic import op
import sqlalchemy as sa

revision = "20261221_ontology_governance_spec"
down_revision = "20261205_relation_review"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("ontology_entities", "ontology_attributes", "ontology_relationships"):
        op.add_column(table, sa.Column("governance_spec", sa.JSON(), nullable=True))


def downgrade():
    for table in ("ontology_relationships", "ontology_attributes", "ontology_entities"):
        op.drop_column(table, "governance_spec")
