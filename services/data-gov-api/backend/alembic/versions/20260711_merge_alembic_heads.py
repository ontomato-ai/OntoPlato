"""merge historical alembic heads

Revision ID: 20260711_merge_alembic_heads
Revises: 20260506_remove_review_item, 20260528_fix_file_type_length, 20260529_document_chunks, 20260709_industry_knowledge_packs
Create Date: 2026-07-11 00:00:00.000000
"""

from __future__ import annotations


revision = "20260711_merge_alembic_heads"
down_revision = (
    "20260506_remove_review_item",
    "20260528_fix_file_type_length",
    "20260529_document_chunks",
    "20260709_industry_knowledge_packs",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No-op merge revision used to restore a single Alembic head."""


def downgrade() -> None:
    """No-op merge revision."""
