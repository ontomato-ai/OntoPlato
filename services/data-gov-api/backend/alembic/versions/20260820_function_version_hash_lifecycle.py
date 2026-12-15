"""Allow immutable Function restores to create a new version row."""

from alembic import op


revision = "20260820_function_version_hash_lifecycle"
down_revision = "20260820_ontology_function_code_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_ontology_function_version_hash",
        "ontology_function_versions",
        type_="unique",
    )
    op.create_index(
        "idx_ontology_function_versions_hash",
        "ontology_function_versions",
        ["function_id", "content_hash"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_ontology_function_versions_hash",
        table_name="ontology_function_versions",
    )
    op.create_unique_constraint(
        "uq_ontology_function_version_hash",
        "ontology_function_versions",
        ["function_id", "content_hash"],
    )
