"""补 structured_document_facts 的单列索引（契约要求 index=True 的列有同名索引）。"""

from alembic import op


revision = "20261028b_structured_fact_indexes"
down_revision = "20261028_structured_facts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_structured_document_facts_project_id "
        "ON structured_document_facts (project_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_structured_document_facts_source_id "
        "ON structured_document_facts (source_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_structured_document_facts_fact_type "
        "ON structured_document_facts (fact_type)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_structured_document_facts_fact_type")
    op.execute("DROP INDEX IF EXISTS ix_structured_document_facts_source_id")
    op.execute("DROP INDEX IF EXISTS ix_structured_document_facts_project_id")
