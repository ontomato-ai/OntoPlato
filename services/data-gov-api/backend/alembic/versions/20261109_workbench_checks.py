"""Persist rebuildable workbench check projections, preserving existing business data."""
from alembic import op
import sqlalchemy as sa

revision = "20261109_workbench_checks"
down_revision = "20261102_ai_agents"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workbench_check_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("input_fingerprint", sa.String(64)),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("checked_at", sa.DateTime()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("requested_at", sa.DateTime()),
        sa.Column("error", sa.Text()),
        sa.UniqueConstraint("project_id", "ontology_id", name="uq_workbench_check_identity"),
    )


def downgrade():
    op.drop_table("workbench_check_snapshots")
