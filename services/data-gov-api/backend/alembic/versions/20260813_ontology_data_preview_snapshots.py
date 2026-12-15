"""Persist content-addressed ontology data preview snapshots."""

from alembic import op
import sqlalchemy as sa


revision = "20260813_ontology_data_preview_snapshots"
down_revision = "20260813_api_source_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_data_preview_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("fingerprint", sa.String(length=128), nullable=False),
        sa.Column("request_limit", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ready"),
        sa.Column("llm_structuring_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("rule_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("result_payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("idx_ontology_data_preview_snapshots_project", "ontology_data_preview_snapshots", ["project_id"])
    op.create_index("idx_ontology_data_preview_snapshots_ontology", "ontology_data_preview_snapshots", ["ontology_id"])
    op.create_index("idx_ontology_data_preview_snapshots_fingerprint", "ontology_data_preview_snapshots", ["fingerprint"])
    op.create_index("idx_ontology_data_preview_snapshots_status", "ontology_data_preview_snapshots", ["status"])
    op.create_index("idx_ontology_data_preview_snapshots_created", "ontology_data_preview_snapshots", ["created_at"])
    op.create_index(
        "idx_ontology_data_preview_snapshot_lookup",
        "ontology_data_preview_snapshots",
        ["project_id", "ontology_id", "fingerprint", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("ontology_data_preview_snapshots")
