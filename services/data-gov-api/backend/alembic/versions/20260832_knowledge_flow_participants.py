"""Project-level shared flow participants (lanes)."""

from alembic import op
import sqlalchemy as sa


revision = "20260832_knowledge_flow_participants"
down_revision = "20260831_knowledge_flow_lane_positions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_flow_participants",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=True, server_default=sa.text("now()")),
        sa.UniqueConstraint("project_id", "name", name="uq_knowledge_flow_participants_project_name"),
    )
    op.create_index(
        "idx_knowledge_flow_participants_project",
        "knowledge_flow_participants",
        ["project_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_knowledge_flow_participants_project", table_name="knowledge_flow_participants")
    op.drop_table("knowledge_flow_participants")
