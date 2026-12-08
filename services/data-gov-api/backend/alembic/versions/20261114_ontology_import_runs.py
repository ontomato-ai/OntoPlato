"""迁移导入请求幂等与事务 outbox。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = "20261114_ontology_import_runs"
down_revision = "20261111_merge_sync_heads"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("ontology_import_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("target_project_id", sa.Integer()),
        sa.Column("package_hash", sa.String(64), nullable=False),
        sa.Column("selection_hash", sa.String(64), nullable=False),
        sa.Column("project_id", sa.Integer()), sa.Column("ontology_id", sa.Integer()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("compile_status", sa.String(24), nullable=False),
        sa.Column("task_id", sa.String(36)),
        sa.Column("result", postgresql.JSONB(), nullable=False),
        sa.Column("compile_result", postgresql.JSONB(), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_ontology_import_user_key"))
    op.create_table("ontology_import_outbox",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("ontology_import_runs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("task_id", sa.String(36)), sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("available_at", sa.DateTime(), nullable=False), sa.Column("error", sa.Text()))
    op.create_index("ix_ontology_import_outbox_due", "ontology_import_outbox", ["available_at"],
                    postgresql_where=sa.text("status = 'pending'"))


def downgrade():
    op.drop_table("ontology_import_outbox")
    op.drop_table("ontology_import_runs")
