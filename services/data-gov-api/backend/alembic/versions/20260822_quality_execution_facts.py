"""Add durable quality execution facts and bounded failure locators."""

from alembic import op
import sqlalchemy as sa


revision = "20260822_quality_execution_facts"
down_revision = "20260822_source_change_contract"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quality_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("datasource_id", sa.Integer(), nullable=False),
        sa.Column("source_revision", sa.String(length=128), nullable=False),
        sa.Column("schema_revision", sa.String(length=128), nullable=False),
        sa.Column("check_plan_digest", sa.String(length=128), nullable=False),
        sa.Column("scan_scope", sa.String(length=16), nullable=False, server_default="full"),
        sa.Column("execution_mode", sa.String(length=64), nullable=False, server_default="pending"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_partitions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_partitions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.JSON(), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id"),
    )
    op.create_index("ix_quality_runs_run_id", "quality_runs", ["run_id"], unique=True)
    op.create_index(
        "idx_quality_runs_scope",
        "quality_runs",
        ["project_id", "datasource_id", "source_revision"],
    )
    op.create_index(
        "idx_quality_runs_status_created",
        "quality_runs",
        ["status", "created_at"],
    )

    op.create_table(
        "quality_check_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("check_run_id", sa.String(length=100), nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("check_key", sa.String(length=128), nullable=False),
        sa.Column("dimension", sa.String(length=64), nullable=False),
        sa.Column("table_name", sa.String(length=255), nullable=True),
        sa.Column("field_name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("scan_scope", sa.String(length=16), nullable=False, server_default="unknown"),
        sa.Column("execution_mode", sa.String(length=64), nullable=False, server_default="pending"),
        sa.Column("query_digest", sa.String(length=128), nullable=True),
        sa.Column("metrics", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.JSON(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["quality_runs.run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("check_run_id"),
    )
    op.create_index("ix_quality_check_runs_check_run_id", "quality_check_runs", ["check_run_id"], unique=True)
    op.create_index("idx_quality_check_runs_run_status", "quality_check_runs", ["run_id", "status"])
    op.create_index(
        "idx_quality_check_runs_scope",
        "quality_check_runs",
        ["run_id", "table_name", "field_name"],
    )

    op.create_table(
        "quality_metrics",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("check_run_id", sa.String(length=100), nullable=False),
        sa.Column("check_key", sa.String(length=128), nullable=False),
        sa.Column("dimension", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("scan_scope", sa.String(length=16), nullable=False),
        sa.Column("evidence_basis", sa.String(length=128), nullable=False),
        sa.Column("actual_value", sa.JSON(), nullable=True),
        sa.Column("expected_value", sa.JSON(), nullable=True),
        sa.Column("denominator", sa.BigInteger(), nullable=True),
        sa.Column("affected_count", sa.BigInteger(), nullable=True),
        sa.Column("affected_percentage", sa.JSON(), nullable=True),
        sa.Column("score", sa.JSON(), nullable=True),
        sa.Column("execution_ref", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["quality_runs.run_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["check_run_id"], ["quality_check_runs.check_run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_quality_metrics_run_dimension",
        "quality_metrics",
        ["run_id", "dimension", "check_key"],
    )

    op.create_table(
        "quality_failure_locators",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("locator_id", sa.String(length=100), nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=False),
        sa.Column("check_run_id", sa.String(length=100), nullable=False),
        sa.Column("source_revision", sa.String(length=128), nullable=False),
        sa.Column("table_name", sa.String(length=255), nullable=False),
        sa.Column("field_name", sa.String(length=255), nullable=True),
        sa.Column("locator_kind", sa.String(length=32), nullable=False),
        sa.Column("row_locator", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("business_key", sa.JSON(), nullable=True),
        sa.Column("sample_value", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["quality_runs.run_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["check_run_id"], ["quality_check_runs.check_run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("locator_id"),
    )
    op.create_index(
        "ix_quality_failure_locators_locator_id",
        "quality_failure_locators",
        ["locator_id"],
        unique=True,
    )
    op.create_index(
        "idx_quality_failure_locators_scope",
        "quality_failure_locators",
        ["run_id", "table_name", "field_name"],
    )


def downgrade() -> None:
    op.drop_index("idx_quality_failure_locators_scope", table_name="quality_failure_locators")
    op.drop_index("ix_quality_failure_locators_locator_id", table_name="quality_failure_locators")
    op.drop_table("quality_failure_locators")
    op.drop_index("idx_quality_metrics_run_dimension", table_name="quality_metrics")
    op.drop_table("quality_metrics")
    op.drop_index("idx_quality_check_runs_scope", table_name="quality_check_runs")
    op.drop_index("idx_quality_check_runs_run_status", table_name="quality_check_runs")
    op.drop_index("ix_quality_check_runs_check_run_id", table_name="quality_check_runs")
    op.drop_table("quality_check_runs")
    op.drop_index("idx_quality_runs_status_created", table_name="quality_runs")
    op.drop_index("idx_quality_runs_scope", table_name="quality_runs")
    op.drop_index("ix_quality_runs_run_id", table_name="quality_runs")
    op.drop_table("quality_runs")
