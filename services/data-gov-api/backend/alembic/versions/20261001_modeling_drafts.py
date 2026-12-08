"""本体建模草稿表（AI / 人声明式写下的建模意图，编译后才落正式本体）。

口径：`docs/architecture/2026-10-01-建模草稿与编译器口径.md`。
本迁移只建表；草稿的语义（编译诊断、preview/apply）在 `services/ontology_modeling_draft.py`。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261001_modeling_drafts"
down_revision = "20261001_ontology_locks"
branch_labels = None
depends_on = None


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if "ontology_modeling_drafts" in _tables(bind):
        return
    op.create_table(
        "ontology_modeling_drafts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("draft_key", sa.String(length=200), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("title", sa.String(length=400), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("last_preview", sa.JSON(), nullable=True),
        sa.Column("last_error", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by_conversation_id", sa.String(length=100), nullable=True),
        sa.Column("created_by_agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("applied_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_ontology_modeling_drafts_ontology_id", "ontology_modeling_drafts", ["ontology_id"])
    op.create_index("ix_ontology_modeling_drafts_project_id", "ontology_modeling_drafts", ["project_id"])
    op.create_index(
        "ix_ontology_modeling_drafts_key",
        "ontology_modeling_drafts",
        ["ontology_id", "draft_key"],
    )
    op.create_index(
        "ix_ontology_modeling_drafts_project",
        "ontology_modeling_drafts",
        ["project_id", "status"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    if "ontology_modeling_drafts" in _tables(bind):
        op.drop_table("ontology_modeling_drafts")
