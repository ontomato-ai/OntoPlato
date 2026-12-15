"""Add durable ontology Action / Function draft generation jobs."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_capability_draft_jobs"
down_revision = "20260820_schema_index_contract"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def _json_default(value: str) -> sa.TextClause:
    return sa.text(f"'{value}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "ontology_capability_draft_generation_jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("capability_kind", sa.String(length=32), nullable=False),
        sa.Column("capability_key", sa.String(length=200), nullable=True),
        sa.Column("request_snapshot", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("result_snapshot", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("model_snapshot", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("celery_task_id", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("progress_stage", sa.String(length=64), nullable=False, server_default="queued"),
        sa.Column("error_details", JSON_TYPE, nullable=False, server_default=_json_default("{}")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )
    for index_name, column, unique in (
        ("idx_cap_draft_job_id", "job_id", True),
        ("idx_cap_draft_project", "project_id", False),
        ("idx_cap_draft_ontology", "ontology_id", False),
        ("idx_cap_draft_entity", "entity_id", False),
        ("idx_cap_draft_revision", "ontology_revision_id", False),
        ("idx_cap_draft_kind", "capability_kind", False),
        ("idx_cap_draft_task", "celery_task_id", False),
        ("idx_cap_draft_status", "status", False),
        ("idx_cap_draft_creator", "created_by", False),
    ):
        op.create_index(index_name, "ontology_capability_draft_generation_jobs", [column], unique=unique)
    op.create_index(
        "idx_ontology_capability_draft_jobs_scope",
        "ontology_capability_draft_generation_jobs",
        ["project_id", "ontology_id", "entity_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_ontology_capability_draft_jobs_scope",
        table_name="ontology_capability_draft_generation_jobs",
    )
    for index_name in reversed(
        (
            "idx_cap_draft_job_id",
            "idx_cap_draft_project",
            "idx_cap_draft_ontology",
            "idx_cap_draft_entity",
            "idx_cap_draft_revision",
            "idx_cap_draft_kind",
            "idx_cap_draft_task",
            "idx_cap_draft_status",
            "idx_cap_draft_creator",
        )
    ):
        op.drop_index(index_name, table_name="ontology_capability_draft_generation_jobs")
    op.drop_table("ontology_capability_draft_generation_jobs")
