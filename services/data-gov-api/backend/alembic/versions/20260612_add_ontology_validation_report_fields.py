"""Add ontology validation report fields.

Revision ID: 20260612_ontology_validation_fields
Revises: 20260612_remove_legacy_approval
Create Date: 2026-06-12
"""

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260612_ontology_validation_fields"
down_revision = "20260612_remove_legacy_approval"
branch_labels = None
depends_on = None


JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def _has_table(inspector, table_name: str) -> bool:
    return table_name in inspector.get_table_names()


def _has_column(inspector, table_name: str, column_name: str) -> bool:
    if not _has_table(inspector, table_name):
        return False
    return any(column["name"] == column_name for column in inspector.get_columns(table_name))


def _add_column_if_missing(inspector, table_name: str, column: sa.Column) -> None:
    if not _has_column(inspector, table_name, column.name):
        op.add_column(table_name, column)


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute(
            """
ALTER TABLE IF EXISTS ontology_validation_reports
    ADD COLUMN IF NOT EXISTS principle_results JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS checker_results JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS dimension_scores JSONB DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS ai_reasoning TEXT,
    ADD COLUMN IF NOT EXISTS issues JSONB DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS suggestions JSONB DEFAULT '[]'::jsonb;
            """
        )
        return
    inspector = sa.inspect(op.get_bind())
    if not _has_table(inspector, "ontology_validation_reports"):
        return

    _add_column_if_missing(
        inspector,
        "ontology_validation_reports",
        sa.Column("principle_results", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    _add_column_if_missing(
        inspector,
        "ontology_validation_reports",
        sa.Column("checker_results", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    _add_column_if_missing(
        inspector,
        "ontology_validation_reports",
        sa.Column("dimension_scores", JSON_TYPE, nullable=True, server_default=sa.text("'{}'::jsonb")),
    )
    _add_column_if_missing(inspector, "ontology_validation_reports", sa.Column("ai_reasoning", sa.Text(), nullable=True))
    _add_column_if_missing(
        inspector,
        "ontology_validation_reports",
        sa.Column("issues", JSON_TYPE, nullable=True, server_default=sa.text("'[]'::jsonb")),
    )
    _add_column_if_missing(
        inspector,
        "ontology_validation_reports",
        sa.Column("suggestions", JSON_TYPE, nullable=True, server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    pass
