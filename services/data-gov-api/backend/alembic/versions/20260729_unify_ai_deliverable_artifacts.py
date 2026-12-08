"""unify conversation deliverables with the governed artifact protocol

Revision ID: 20260729_artifact_protocol
Revises: 20260728_llm_mapping_profiles
Create Date: 2026-07-29 12:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260729_artifact_protocol"
down_revision = "20260728_llm_mapping_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "artifact_bundles",
        "data_source_id",
        existing_type=sa.Integer(),
        nullable=True,
    )
    op.add_column("artifact_bundles", sa.Column("conversation_id", sa.String(length=100), nullable=True))
    op.add_column("artifact_bundles", sa.Column("source_message_id", sa.String(length=100), nullable=True))
    op.create_index(
        "ix_artifact_bundles_conversation_id",
        "artifact_bundles",
        ["conversation_id"],
    )
    op.create_index(
        "ix_artifact_bundles_source_message_id",
        "artifact_bundles",
        ["source_message_id"],
    )
    op.create_index(
        "idx_artifact_bundle_conversation_message",
        "artifact_bundles",
        ["conversation_id", "source_message_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_artifact_bundle_conversation_message", table_name="artifact_bundles")
    op.drop_index("ix_artifact_bundles_source_message_id", table_name="artifact_bundles")
    op.drop_index("ix_artifact_bundles_conversation_id", table_name="artifact_bundles")
    op.drop_column("artifact_bundles", "source_message_id")
    op.drop_column("artifact_bundles", "conversation_id")
    op.alter_column(
        "artifact_bundles",
        "data_source_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
