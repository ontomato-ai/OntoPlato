"""Repair single-column fingerprint index coverage for mapping rule versions.

The original ``20260826_mapping_rule_source_binding`` migration created one
composite ``(schema_fingerprint, data_fingerprint)`` index and no
``policy_revision`` index, while the ORM contract declares single-column
indexes on all three columns.  Databases that already applied that revision
need this idempotent repair so the startup schema contract check passes.
"""

from alembic import op


revision = "20260827_mapping_rule_fingerprint_index_contract"
down_revision = "20260826_ontology_namespace_harness_draft_rename"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_ontology_mapping_rule_versions_schema_fingerprint
        ON ontology_mapping_rule_versions (schema_fingerprint)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_ontology_mapping_rule_versions_data_fingerprint
        ON ontology_mapping_rule_versions (data_fingerprint)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_ontology_mapping_rule_versions_policy_revision
        ON ontology_mapping_rule_versions (policy_revision)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_ontology_mapping_rule_versions_policy_revision")
    op.execute("DROP INDEX IF EXISTS ix_ontology_mapping_rule_versions_data_fingerprint")
    op.execute("DROP INDEX IF EXISTS ix_ontology_mapping_rule_versions_schema_fingerprint")
