"""Remove security_barrier from the data-sync source views for keyset plans.

The reader always queries these views with
``project_id/datasource_id/table_name`` equality plus a keyset bound
(``row_index > ?`` / ``row_key > ?``) ordered by the same column and a small
LIMIT.  ``security_barrier = true`` prevents the planner from flattening the
view, so PostgreSQL materializes the whole (project, table) row set and sorts
it before applying LIMIT — a full Seq Scan + Sort on every page read
(measured ~730ms for a 31k-row table).  Without the barrier the join flattens
and the planner uses ``idx_dr_ds_table_row`` / ``idx_dr_ds_table_key`` as an
ordered keyset scan, stopping after ``limit`` rows (measured ~14ms).

Removing the barrier is safe for this contract: the view selects plain
columns only (no user-defined functions or leaky expressions), and the
read-only ``datagov_sync_reader`` role already holds SELECT on the whole view.

Revision ID: 20260833_source_view_planner_flatten
Revises: 20260832_knowledge_flow_participants
Create Date: 2026-08-28
"""

from alembic import op


revision = "20260833_source_view_planner_flatten"
down_revision = "20260832_knowledge_flow_participants"
branch_labels = None
depends_on = None


def _replace_source_views(*, barrier: bool) -> None:
    barrier_clause = "WITH (security_barrier = true)\n" if barrier else ""
    op.execute(
        f"""
        CREATE OR REPLACE VIEW public.data_sync_source_rows_v1
        {barrier_clause}
        AS
        SELECT source.project_id,
               source_row.datasource_id,
               source.type AS datasource_type,
               source_row.table_name,
               source_row.row_index,
               source_row.row_data
        FROM public.datasource_rows AS source_row
        JOIN public.data_sources AS source
          ON source.id = source_row.datasource_id
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE VIEW public.data_sync_source_rows_v2
        {barrier_clause}
        AS
        SELECT source.project_id,
               source_row.datasource_id,
               source.type AS datasource_type,
               source_row.table_name,
               source_row.row_key,
               source_row.row_index,
               source_row.row_data,
               source_row.row_hash,
               source_row.row_version,
               source_row.data_revision_id,
               source_row.row_state
        FROM public.datasource_rows AS source_row
        JOIN public.data_sources AS source
          ON source.id = source_row.datasource_id
        """
    )
    # CREATE OR REPLACE VIEW keeps existing grants, but re-assert them so the
    # read-only data-plane role survives any manual replacement.
    for view_name in ("data_sync_source_rows_v1", "data_sync_source_rows_v2"):
        op.execute(f"REVOKE ALL ON public.{view_name} FROM PUBLIC")
        op.execute(
            f"""
            DO $$
            BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datagov_sync_reader') THEN
                GRANT SELECT ON public.{view_name} TO datagov_sync_reader;
              END IF;
            END
            $$
            """
        )


def upgrade() -> None:
    _replace_source_views(barrier=False)


def downgrade() -> None:
    _replace_source_views(barrier=True)
