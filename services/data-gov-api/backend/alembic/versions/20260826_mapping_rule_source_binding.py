"""Bind executable mapping rule versions to source revisions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260826_mapping_rule_source_binding"
down_revision = "20260825_source_change_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_mapping_rule_versions",
        sa.Column(
            "schema_snapshot_id",
            sa.Integer(),
            sa.ForeignKey("schema_snapshots.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "ontology_mapping_rule_versions",
        sa.Column("schema_fingerprint", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "ontology_mapping_rule_versions",
        sa.Column(
            "data_revision_id",
            sa.BigInteger(),
            sa.ForeignKey("source_data_revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "ontology_mapping_rule_versions",
        sa.Column("data_fingerprint", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "ontology_mapping_rule_versions",
        sa.Column(
            "source_change_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "ontology_mapping_rule_versions",
        sa.Column("policy_revision", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "idx_mapping_rule_version_schema_snapshot",
        "ontology_mapping_rule_versions",
        ["schema_snapshot_id"],
    )
    op.create_index(
        "idx_mapping_rule_version_data_revision",
        "ontology_mapping_rule_versions",
        ["data_revision_id"],
    )
    op.create_index(
        "ix_ontology_mapping_rule_versions_schema_fingerprint",
        "ontology_mapping_rule_versions",
        ["schema_fingerprint"],
    )
    op.create_index(
        "ix_ontology_mapping_rule_versions_data_fingerprint",
        "ontology_mapping_rule_versions",
        ["data_fingerprint"],
    )
    op.create_index(
        "ix_ontology_mapping_rule_versions_policy_revision",
        "ontology_mapping_rule_versions",
        ["policy_revision"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_mapping_rule_versions_policy_revision",
        table_name="ontology_mapping_rule_versions",
    )
    op.drop_index(
        "ix_ontology_mapping_rule_versions_data_fingerprint",
        table_name="ontology_mapping_rule_versions",
    )
    op.drop_index(
        "ix_ontology_mapping_rule_versions_schema_fingerprint",
        table_name="ontology_mapping_rule_versions",
    )
    op.drop_index(
        "idx_mapping_rule_version_data_revision",
        table_name="ontology_mapping_rule_versions",
    )
    op.drop_index(
        "idx_mapping_rule_version_schema_snapshot",
        table_name="ontology_mapping_rule_versions",
    )
    op.drop_column("ontology_mapping_rule_versions", "policy_revision")
    op.drop_column("ontology_mapping_rule_versions", "source_change_ids")
    op.drop_column("ontology_mapping_rule_versions", "data_fingerprint")
    op.drop_column("ontology_mapping_rule_versions", "data_revision_id")
    op.drop_column("ontology_mapping_rule_versions", "schema_fingerprint")
    op.drop_column("ontology_mapping_rule_versions", "schema_snapshot_id")
