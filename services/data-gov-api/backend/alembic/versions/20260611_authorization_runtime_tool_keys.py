"""Rename authorization envelope runtime tool column.

Revision ID: 20260611_runtime_tool_keys
Create Date: 2026-06-11
"""

from alembic import context, op
import sqlalchemy as sa


revision = "20260611_runtime_tool_keys"
down_revision = "20260601_timeline_events"
branch_labels = None
depends_on = None


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return {column["name"] for column in inspector.get_columns(table_name)}


def upgrade():
    if context.is_offline_mode():
        op.execute(
            """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name='authorization_envelopes' AND column_name='allowed_tool_keys'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name='authorization_envelopes' AND column_name='runtime_tool_keys'
    ) THEN
        ALTER TABLE authorization_envelopes RENAME COLUMN allowed_tool_keys TO runtime_tool_keys;
    ELSIF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name='authorization_envelopes' AND column_name='runtime_tool_keys'
    ) THEN
        ALTER TABLE authorization_envelopes ADD COLUMN runtime_tool_keys JSON;
    END IF;
END $$;
            """
        )
        return
    columns = _columns("authorization_envelopes")
    if "runtime_tool_keys" not in columns and "allowed_tool_keys" in columns:
        op.alter_column(
            "authorization_envelopes",
            "allowed_tool_keys",
            new_column_name="runtime_tool_keys",
        )
    elif "runtime_tool_keys" not in columns:
        op.add_column(
            "authorization_envelopes",
            sa.Column("runtime_tool_keys", sa.JSON(), nullable=True),
        )


def downgrade():
    if context.is_offline_mode():
        op.execute(
            """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name='authorization_envelopes' AND column_name='runtime_tool_keys'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name='authorization_envelopes' AND column_name='allowed_tool_keys'
    ) THEN
        ALTER TABLE authorization_envelopes RENAME COLUMN runtime_tool_keys TO allowed_tool_keys;
    END IF;
END $$;
            """
        )
        return
    columns = _columns("authorization_envelopes")
    if "allowed_tool_keys" not in columns and "runtime_tool_keys" in columns:
        op.alter_column(
            "authorization_envelopes",
            "runtime_tool_keys",
            new_column_name="allowed_tool_keys",
        )
