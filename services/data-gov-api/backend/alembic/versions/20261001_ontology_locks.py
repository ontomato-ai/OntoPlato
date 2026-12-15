"""本体锁定表（业务域 / 对象 / 属性 / 关系的不可变契约）。

口径：`docs/architecture/2026-10-01-本体锁定与写门禁口径.md`。
本迁移只建表；锁的语义（有效锁级联、写门禁、解锁限制）在 `services/ontology_locks.py`。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261001_ontology_locks"
down_revision = "20260925_withdraw_agent_plane"
branch_labels = None
depends_on = None


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if "ontology_locks" in _tables(bind):
        return
    op.create_table(
        "ontology_locks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_key", sa.String(length=400), nullable=False),
        sa.Column("cascade", sa.Boolean(), server_default=sa.true()),
        sa.Column("allow_extend", sa.Boolean(), server_default=sa.false()),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("locked_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("locked_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("unlocked_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("unlocked_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_ontology_locks_ontology_id", "ontology_locks", ["ontology_id"])
    op.create_index("ix_ontology_locks_project_id", "ontology_locks", ["project_id"])
    op.create_index(
        "ix_ontology_locks_target",
        "ontology_locks",
        ["ontology_id", "target_type", "target_key"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    if "ontology_locks" in _tables(bind):
        op.drop_table("ontology_locks")
