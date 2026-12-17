"""Reserve immutable type UIDs for newly authored platform-generated IDs."""
from alembic import op
import sqlalchemy as sa

revision = "20261128_platform_identity_uid"
down_revision = "20261118_relationship_mapping"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ontology_entities", sa.Column("platform_identity_uid", sa.String(40), nullable=True))
    op.create_unique_constraint(
        "uq_ontology_entity_platform_identity_uid", "ontology_entities", ["platform_identity_uid"]
    )


def downgrade():
    op.drop_constraint("uq_ontology_entity_platform_identity_uid", "ontology_entities", type_="unique")
    op.drop_column("ontology_entities", "platform_identity_uid")
