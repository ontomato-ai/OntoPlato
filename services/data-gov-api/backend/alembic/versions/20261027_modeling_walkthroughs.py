"""逐批建模 walkthrough：批次与条目状态。

批次只是人机推进的工作队列；表/字段裁决仍写建模草稿 decisions，
关系候选仍写 relationship_candidate_reviews / source_relationship_facts。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261027_modeling_walkthroughs"
down_revision = "20261019b_user_security_questions"
branch_labels = None
depends_on = None


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "modeling_walkthroughs" not in tables:
        op.create_table(
            "modeling_walkthroughs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("walkthrough_id", sa.String(length=64), nullable=False),
            sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="SET NULL"), nullable=True),
            sa.Column("dimension", sa.String(length=32), nullable=False, server_default="source"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
            sa.Column("batch_size", sa.Integer(), nullable=False, server_default="4"),
            sa.Column("scope_json", sa.JSON(), nullable=True),
            sa.Column("plan_json", sa.JSON(), nullable=True),
            sa.Column("summary_json", sa.JSON(), nullable=True),
            sa.Column("current_batch_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_modeling_walkthroughs_walkthrough_id", "modeling_walkthroughs", ["walkthrough_id"], unique=True)
        op.create_index("ix_modeling_walkthroughs_project_id", "modeling_walkthroughs", ["project_id"])
        op.create_index("ix_modeling_walkthroughs_ontology_id", "modeling_walkthroughs", ["ontology_id"])
        op.create_index("ix_modeling_walkthroughs_dimension", "modeling_walkthroughs", ["dimension"])
        op.create_index("ix_modeling_walkthroughs_status", "modeling_walkthroughs", ["status"])
        op.create_index(
            "idx_modeling_walkthrough_project_status",
            "modeling_walkthroughs",
            ["project_id", "status"],
        )
        op.create_index(
            "idx_modeling_walkthrough_project_dimension",
            "modeling_walkthroughs",
            ["project_id", "dimension"],
        )

    if "modeling_batches" not in tables:
        op.create_table(
            "modeling_batches",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "walkthrough_pk",
                sa.Integer(),
                sa.ForeignKey("modeling_walkthroughs.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("batch_no", sa.Integer(), nullable=False),
            sa.Column("batch_type", sa.String(length=32), nullable=False, server_default="source"),
            sa.Column("title", sa.String(length=400), nullable=False, server_default=""),
            sa.Column("target_refs_json", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
            sa.Column("summary_json", sa.JSON(), nullable=True),
            sa.Column("applied_revision", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("walkthrough_pk", "batch_no", name="uq_modeling_batch_no"),
        )
        op.create_index("ix_modeling_batches_walkthrough_pk", "modeling_batches", ["walkthrough_pk"])
        op.create_index("ix_modeling_batches_status", "modeling_batches", ["status"])
        op.create_index("idx_modeling_batch_status", "modeling_batches", ["walkthrough_pk", "status"])

    if "modeling_batch_items" not in tables:
        op.create_table(
            "modeling_batch_items",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "batch_pk",
                sa.Integer(),
                sa.ForeignKey("modeling_batches.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("item_type", sa.String(length=40), nullable=False),
            sa.Column("item_key", sa.String(length=500), nullable=False),
            sa.Column("source_refs_json", sa.JSON(), nullable=True),
            sa.Column("proposal_json", sa.JSON(), nullable=True),
            sa.Column("evidence_json", sa.JSON(), nullable=True),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
            sa.Column("decision_json", sa.JSON(), nullable=True),
            sa.Column("applied_ref", sa.String(length=400), nullable=True),
            sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolved_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolved_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("batch_pk", "item_key", name="uq_modeling_batch_item_key"),
        )
        op.create_index("ix_modeling_batch_items_batch_pk", "modeling_batch_items", ["batch_pk"])
        op.create_index("ix_modeling_batch_items_item_type", "modeling_batch_items", ["item_type"])
        op.create_index("ix_modeling_batch_items_status", "modeling_batch_items", ["status"])
        op.create_index("idx_modeling_batch_item_status", "modeling_batch_items", ["batch_pk", "status"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)
    if "modeling_batch_items" in tables:
        op.drop_table("modeling_batch_items")
    if "modeling_batches" in tables:
        op.drop_table("modeling_batches")
    if "modeling_walkthroughs" in tables:
        op.drop_table("modeling_walkthroughs")
