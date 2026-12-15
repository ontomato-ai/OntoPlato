"""来源类型侧车进入稳定读视图，关联键只恢复显式数值。"""
from alembic import op
from services.typed_values_sql import DATA_SYNC_TYPED_JSON_SQL

revision = "20261114_source_typed_values"
down_revision = "20261114_ontology_import_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE OR REPLACE VIEW public.data_sync_source_rows_v2 AS
SELECT source.project_id, source_row.datasource_id, source.type AS datasource_type,
source_row.table_name,source_row.row_key,source_row.row_index,source_row.row_data,
source_row.row_hash,source_row.row_version,source_row.data_revision_id,source_row.row_state,
source_row.source_row_ref
FROM public.datasource_rows source_row JOIN public.data_sources source ON source.id=source_row.datasource_id""")
    op.execute(DATA_SYNC_TYPED_JSON_SQL)


def downgrade():
    # 保留加性视图列，防止依赖读取器在降级期间丢失类型声明。
    op.execute("DROP FUNCTION IF EXISTS public.data_sync_typed_json(jsonb,jsonb)")
