"""Remove DataSource.domain_tags and TableSchema.domain_tags.

The feature was removed from the frontend and API routes; the DB columns
are now orphaned.
"""

from alembic import op
import sqlalchemy as sa


revision = "20260912_remove_datasource_domain_tags"
down_revision = "20260912_conversation_message_embedding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("data_sources", "domain_tags")
    op.drop_column("table_schemas", "domain_tags")


def downgrade() -> None:
    op.add_column(
        "data_sources",
        sa.Column("domain_tags", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "table_schemas",
        sa.Column("domain_tags", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )