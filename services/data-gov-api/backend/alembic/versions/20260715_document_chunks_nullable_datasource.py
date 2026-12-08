"""allow project knowledge documents without datasource registration

Revision ID: 20260715_doc_chunks_nullable_ds
Revises: 20260714_unique_llm_scene
Create Date: 2026-07-15 03:50:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260715_doc_chunks_nullable_ds"
down_revision = "20260714_unique_llm_scene"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "document_chunks",
        "datasource_id",
        existing_type=sa.Integer(),
        nullable=True,
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM document_chunks WHERE datasource_id IS NULL"))
    op.alter_column(
        "document_chunks",
        "datasource_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
