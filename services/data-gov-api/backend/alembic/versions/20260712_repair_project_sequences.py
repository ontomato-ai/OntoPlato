"""repair sequences for tables populated with explicit ids

Revision ID: 20260712_repair_sequences
Revises: 20260711_merge_alembic_heads
Create Date: 2026-07-12 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text


revision = "20260712_repair_sequences"
down_revision = "20260711_merge_alembic_heads"
branch_labels = None
depends_on = None


_SEQUENCE_TABLES = (
    "projects",
    "model_objects",
    "model_properties",
    "model_relationships",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table_name in _SEQUENCE_TABLES:
        bind.execute(text(f"LOCK TABLE {table_name} IN SHARE ROW EXCLUSIVE MODE"))
        sequence_expr = f"pg_get_serial_sequence('{table_name}', 'id')::regclass"
        sequence_last_expr = f"pg_sequence_last_value({sequence_expr})"
        table_max_expr = f"(SELECT COALESCE(MAX(id), 0) FROM {table_name})"
        bind.execute(
            text(
                "SELECT setval("
                f"{sequence_expr}, "
                f"GREATEST({table_max_expr}, COALESCE({sequence_last_expr}, 0), 1), "
                f"{table_max_expr} > 0 OR {sequence_last_expr} IS NOT NULL"
                ")"
            )
        )


def downgrade() -> None:
    """Sequence values are runtime data and cannot be safely reversed."""
