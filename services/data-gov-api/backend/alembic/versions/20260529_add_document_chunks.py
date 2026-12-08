"""Add document_chunks for document modeling sources.

Revision ID: 20260529_document_chunks
Create Date: 2026-05-29
"""

from alembic import op
import sqlalchemy as sa


revision = "20260529_document_chunks"
down_revision = "20260529_p0_3_core_tables"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "document_chunks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("document_id", sa.String(length=128), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file_id", sa.String(length=32), sa.ForeignKey("files.file_id", ondelete="SET NULL"), nullable=True),
        sa.Column("chapter_no", sa.Integer(), nullable=True),
        sa.Column("chapter_title", sa.String(length=500), nullable=True),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("chunk_key", sa.String(length=128), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("keywords", sa.JSON(), nullable=True, server_default=sa.text("'[]'::json")),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("embedding_id", sa.String(length=128), nullable=True),
        sa.Column("source_ref", sa.JSON(), nullable=True, server_default=sa.text("'{}'::json")),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("datasource_id", "chunk_index", name="uq_document_chunks_datasource_index"),
    )
    op.create_index("idx_document_chunks_project_datasource", "document_chunks", ["project_id", "datasource_id"])
    op.create_index("idx_document_chunks_document", "document_chunks", ["document_id"])


def downgrade():
    op.drop_index("idx_document_chunks_document", table_name="document_chunks")
    op.drop_index("idx_document_chunks_project_datasource", table_name="document_chunks")
    op.drop_table("document_chunks")
