"""Install deterministic JSON-text key decoding on the platform source database."""
from alembic import op

from services.source_value_binding_sql import DATA_SYNC_TRY_JSONB_SQL

revision = "20261111_sync_value_binding"
down_revision = "20261109_workbench_checks"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(DATA_SYNC_TRY_JSONB_SQL)


def downgrade():
    op.execute("DROP FUNCTION IF EXISTS public.data_sync_try_jsonb(text)")
