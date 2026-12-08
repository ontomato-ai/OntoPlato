"""Separate source data batch transaction status from user approval."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260824_source_data_batch_approval"
down_revision = "20260824_field_mapping_review_candidates"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.add_column(
        "source_data_change_batches",
        sa.Column("approval_status", sa.String(24), nullable=True, server_default="pending"),
    )
    op.add_column(
        "source_data_change_batches",
        sa.Column("approval_payload", JSONB, nullable=True, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "source_data_change_batches",
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("source_data_change_batches", sa.Column("approved_at", sa.DateTime(), nullable=True))
    op.execute(
        "UPDATE source_data_change_batches SET approval_status = 'pending' WHERE approval_status IS NULL"
    )
    op.execute(
        "UPDATE source_data_change_batches SET approval_payload = '{}'::jsonb WHERE approval_payload IS NULL"
    )
    op.alter_column("source_data_change_batches", "approval_status", nullable=False, server_default="pending")
    op.alter_column("source_data_change_batches", "approval_payload", nullable=False, server_default=sa.text("'{}'::jsonb"))
    op.create_index(
        "idx_source_data_batch_approval",
        "source_data_change_batches",
        ["project_id", "approval_status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_source_data_batch_approval", table_name="source_data_change_batches")
    op.drop_column("source_data_change_batches", "approved_at")
    op.drop_column("source_data_change_batches", "approved_by")
    op.drop_column("source_data_change_batches", "approval_payload")
    op.drop_column("source_data_change_batches", "approval_status")
