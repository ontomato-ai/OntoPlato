"""Make explicitly saved mapping-rule versions executable by default.

Revision ID: 20260804_mapping_rule_no_draft_default
Revises: 20260731_identity_audits
"""

from alembic import op
import sqlalchemy as sa


revision = "20260804_mapping_rule_no_draft_default"
down_revision = "20260731_identity_audits"
branch_labels = None
depends_on = None


def _ensure_alembic_version_storage() -> None:
    """Repair databases stamped past the widening migration with VARCHAR(32)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = inspector.get_columns("alembic_version")
    version_column = next(
        (column for column in columns if column.get("name") == "version_num"),
        None,
    )
    current_type = version_column.get("type") if version_column else None
    current_length = getattr(current_type, "length", None)
    if current_type is not None and current_length is not None and current_length < 64:
        op.alter_column(
            "alembic_version",
            "version_num",
            existing_type=current_type,
            type_=sa.String(64),
            existing_nullable=False,
        )


def upgrade() -> None:
    _ensure_alembic_version_storage()
    op.alter_column(
        "ontology_mapping_rule_versions",
        "status",
        server_default="ready",
    )


def downgrade() -> None:
    op.alter_column(
        "ontology_mapping_rule_versions",
        "status",
        server_default="draft",
    )
