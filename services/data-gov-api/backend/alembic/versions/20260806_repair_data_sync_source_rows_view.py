"""Repair the stable data-sync source view for stamped empty baselines.

Revision ID: 20260806_repair_sync_view
Revises: 20260805_password_reset_tokens
"""

from alembic import op


revision = "20260806_repair_sync_view"
down_revision = "20260805_password_reset_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE VIEW public.data_sync_source_rows_v1
        WITH (security_barrier = true)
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
    op.execute("REVOKE ALL ON public.data_sync_source_rows_v1 FROM PUBLIC")
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datagov_sync_reader') THEN
            GRANT SELECT ON public.data_sync_source_rows_v1 TO datagov_sync_reader;
          END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    # The previous revision already requires this view, so no DDL is needed.
    pass
