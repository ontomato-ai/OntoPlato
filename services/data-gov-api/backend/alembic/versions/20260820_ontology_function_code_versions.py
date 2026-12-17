"""Add immutable, revision-bound Python Function code versions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260820_ontology_function_code_versions"
down_revision = "20260820_user_api_provider_definitions"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.add_column(
        "ontology_functions",
        sa.Column("execution_mode", sa.String(length=32), nullable=False, server_default="http_api"),
    )
    op.add_column(
        "ontology_functions",
        sa.Column("draft_version_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "ontology_functions",
        sa.Column("published_version_id", sa.Integer(), nullable=True),
    )

    op.create_table(
        "ontology_function_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("function_id", sa.Integer(), sa.ForeignKey("ontology_functions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("source_code", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False, server_default="python"),
        sa.Column("runtime_profile", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("dependency_spec", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("capability_policy", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("input_schema", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("output_schema", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("validation_report", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("test_inputs", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("test_results", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("published_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("restored_from_version_id", sa.Integer(), sa.ForeignKey("ontology_function_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("validated_at", sa.DateTime(), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("function_id", "version_no", name="uq_ontology_function_version_no"),
        sa.UniqueConstraint("function_id", "content_hash", name="uq_ontology_function_version_hash"),
    )
    op.create_index("idx_ontology_function_versions_function", "ontology_function_versions", ["function_id"])
    op.create_index("idx_ontology_function_versions_scope", "ontology_function_versions", ["project_id", "ontology_id", "function_id"])
    op.create_index("idx_ontology_function_versions_revision", "ontology_function_versions", ["ontology_revision_id"])
    op.create_index("idx_ontology_function_versions_status", "ontology_function_versions", ["status"])

    op.create_foreign_key(
        "fk_ontology_functions_draft_version",
        "ontology_functions",
        "ontology_function_versions",
        ["draft_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_ontology_functions_published_version",
        "ontology_functions",
        "ontology_function_versions",
        ["published_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_ontology_functions_draft_version", "ontology_functions", ["draft_version_id"])
    op.create_index("idx_ontology_functions_published_version", "ontology_functions", ["published_version_id"])

    op.create_table(
        "ontology_function_codegen_jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(length=100), nullable=False, unique=True),
        sa.Column("function_id", sa.Integer(), sa.ForeignKey("ontology_functions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("request_snapshot", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("model_snapshot", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("result_version_id", sa.Integer(), sa.ForeignKey("ontology_function_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("celery_task_id", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("error_details", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )
    op.create_index("idx_ontology_function_codegen_jobs_job", "ontology_function_codegen_jobs", ["job_id"])
    op.create_index("idx_ontology_function_codegen_jobs_scope", "ontology_function_codegen_jobs", ["project_id", "ontology_id", "function_id", "created_at"])
    op.create_index("idx_ontology_function_codegen_jobs_status", "ontology_function_codegen_jobs", ["status"])


def downgrade() -> None:
    op.drop_index("idx_ontology_function_codegen_jobs_status", table_name="ontology_function_codegen_jobs")
    op.drop_index("idx_ontology_function_codegen_jobs_scope", table_name="ontology_function_codegen_jobs")
    op.drop_index("idx_ontology_function_codegen_jobs_job", table_name="ontology_function_codegen_jobs")
    op.drop_table("ontology_function_codegen_jobs")
    op.drop_index("idx_ontology_functions_published_version", table_name="ontology_functions")
    op.drop_index("idx_ontology_functions_draft_version", table_name="ontology_functions")
    op.drop_constraint("fk_ontology_functions_published_version", "ontology_functions", type_="foreignkey")
    op.drop_constraint("fk_ontology_functions_draft_version", "ontology_functions", type_="foreignkey")
    op.drop_index("idx_ontology_function_versions_status", table_name="ontology_function_versions")
    op.drop_index("idx_ontology_function_versions_revision", table_name="ontology_function_versions")
    op.drop_index("idx_ontology_function_versions_scope", table_name="ontology_function_versions")
    op.drop_index("idx_ontology_function_versions_function", table_name="ontology_function_versions")
    op.drop_table("ontology_function_versions")
    op.drop_column("ontology_functions", "published_version_id")
    op.drop_column("ontology_functions", "draft_version_id")
    op.drop_column("ontology_functions", "execution_mode")
