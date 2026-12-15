"""Add durable impact and release-ack metadata for source-change batches."""

from alembic import op
import sqlalchemy as sa


revision = "20260825_source_change_hardening"
down_revision = "20260825_ontology_distribution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {item["name"] for item in inspector.get_columns("source_data_change_batches")}
    if "impact_payload" not in columns:
        op.add_column(
            "source_data_change_batches",
            sa.Column("impact_payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {item["name"] for item in inspector.get_columns("source_data_change_batches")}
    if "impact_payload" in columns:
        op.drop_column("source_data_change_batches", "impact_payload")
