"""describe historical sync identifiers as plugin-owned audit references

Revision ID: 20260716_sync_audit_refs
Revises: 20260716_remove_host_m3_legacy
Create Date: 2026-07-16 23:40:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260716_sync_audit_refs"
down_revision = "20260716_remove_host_m3_legacy"
branch_labels = None
depends_on = None


_COMMENTS = {
    ("release_batches", "namespace_id"): "数据同步插件命名空间的历史审计引用",
    ("release_logs", "target_id"): "数据同步插件目标的历史审计引用",
    ("release_results", "target_id"): "数据同步插件目标的历史审计引用",
    ("release_tasks", "target_id"): "数据同步插件目标的历史审计引用",
    ("remote_operations", "namespace_id"): "数据同步插件命名空间的历史审计引用",
    ("remote_operations", "target_id"): "数据同步插件目标的历史审计引用",
}


def _apply_comments(values: dict[tuple[str, str], str | None]) -> None:
    bind = op.get_bind()
    for (table_name, column_name), comment in values.items():
        exists = bind.execute(
            sa.text("""
                SELECT 1 FROM information_schema.columns
                WHERE table_schema='public' AND table_name=:table_name AND column_name=:column_name
            """),
            {"table_name": table_name, "column_name": column_name},
        ).scalar()
        if not exists:
            continue
        qualified = f'public."{table_name}"."{column_name}"'
        if comment is None:
            bind.execute(sa.text(f"COMMENT ON COLUMN {qualified} IS NULL"))
        else:
            escaped = comment.replace("'", "''")
            bind.execute(sa.text(f"COMMENT ON COLUMN {qualified} IS '{escaped}'"))


def upgrade() -> None:
    _apply_comments(_COMMENTS)


def downgrade() -> None:
    _apply_comments({key: None for key in _COMMENTS})
