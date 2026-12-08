"""Consolidate redundant datasource_rows indexes.

Three single-purpose indexes duplicate the leading columns of the keyset
indexes added for the data-sync data plane:

- ``idx_dr_ds_table (datasource_id, table_name)`` — fully covered by the
  ``idx_dr_ds_table_row (datasource_id, table_name, row_index)`` prefix and by
  ``idx_dr_ds_table_key``.
- ``ix_datasource_rows_datasource_id`` — covered by the same composite prefix
  (FK cascades only require an index with ``datasource_id`` leading).
- ``ix_datasource_rows_data_revision_id`` — duplicated by
  ``idx_dr_data_revision`` (created in 20260822_source_change_contract).
- ``uq_datasource_rows_active_key`` — byte-for-byte duplicate of
  ``idx_dr_ds_table_key`` (same columns, same partial predicate); keeping both
  doubles the uniqueness enforcement cost on every write.

Every extra index costs roughly one extra btree entry, WAL and vacuum work
per row write.  File imports write millions of ``datasource_rows`` rows, so
dropping these four shrinks import write amplification and table bloat.

Revision ID: 20260834_consolidate_datasource_rows_indexes
Revises: 20260833_source_view_planner_flatten
Create Date: 2026-08-28
"""

from alembic import op


revision = "20260834_consolidate_datasource_rows_indexes"
down_revision = "20260833_source_view_planner_flatten"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for index_name in (
        "idx_dr_ds_table",
        "ix_datasource_rows_datasource_id",
        "ix_datasource_rows_data_revision_id",
        "uq_datasource_rows_active_key",
    ):
        op.execute(f"DROP INDEX IF EXISTS public.{index_name}")


def downgrade() -> None:
    op.execute(
        "CREATE INDEX idx_dr_ds_table ON public.datasource_rows (datasource_id, table_name)"
    )
    op.execute(
        "CREATE INDEX ix_datasource_rows_datasource_id ON public.datasource_rows (datasource_id)"
    )
    op.execute(
        "CREATE INDEX ix_datasource_rows_data_revision_id ON public.datasource_rows (data_revision_id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_datasource_rows_active_key "
        "ON public.datasource_rows (datasource_id, table_name, row_key) "
        "WHERE row_state <> 'deleted'"
    )
