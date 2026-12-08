"""Tag structured ontology records with their four-layer home.

Revision ID: 20261130_ontology_layer_tags
Revises: 20261129_relation_identity
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa


revision = "20261130_ontology_layer_tags"
down_revision = "20261129_relation_identity"
branch_labels = None
depends_on = None


_LAYERS = {
    "ontology_entities": "fact",
    "ontology_attributes": "fact",
    "ontology_relationships": "fact",
    "ontology_actions": "capability",
    "ontology_functions": "capability",
}


def upgrade():
    for table, layer in _LAYERS.items():
        op.add_column(
            table,
            sa.Column(
                "ontology_layer",
                sa.String(length=24),
                server_default="legacy",
                nullable=False,
            ),
        )


def downgrade():
    for table in reversed(tuple(_LAYERS)):
        op.drop_column(table, "ontology_layer")
