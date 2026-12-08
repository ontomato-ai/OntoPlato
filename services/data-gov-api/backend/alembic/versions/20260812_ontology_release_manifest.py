"""Add immutable ontology release manifest references."""
from alembic import op
import sqlalchemy as sa

revision = "20260812_ontology_release_manifest"
down_revision = "20260812_ontology_versioning_indexes"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("ontology_versions", sa.Column("semantic_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=True))
    op.add_column("ontology_versions", sa.Column("mapping_bundle_id", sa.Integer(), sa.ForeignKey("ontology_mapping_bundles.id", ondelete="RESTRICT"), nullable=True))
    op.add_column("ontology_versions", sa.Column("release_manifest", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("ontology_versions", sa.Column("content_hash", sa.String(length=128), nullable=True))
    op.add_column("ontology_versions", sa.Column("release_kind", sa.String(length=32), nullable=False, server_default="published"))
    op.add_column("ontology_versions", sa.Column("compatibility", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.create_index("ix_ontology_versions_semantic_revision_id", "ontology_versions", ["semantic_revision_id"])
    op.create_index("ix_ontology_versions_mapping_bundle_id", "ontology_versions", ["mapping_bundle_id"])
    op.create_index("ix_ontology_versions_content_hash", "ontology_versions", ["content_hash"])

def downgrade() -> None:
    op.drop_index("ix_ontology_versions_content_hash", table_name="ontology_versions")
    op.drop_index("ix_ontology_versions_mapping_bundle_id", table_name="ontology_versions")
    op.drop_index("ix_ontology_versions_semantic_revision_id", table_name="ontology_versions")
    for column in ("compatibility", "release_kind", "content_hash", "release_manifest", "mapping_bundle_id", "semantic_revision_id"):
        op.drop_column("ontology_versions", column)
