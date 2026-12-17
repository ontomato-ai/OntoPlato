"""Add project-scoped external ontology three-way sync state."""

from alembic import op
import sqlalchemy as sa


revision = "20260812_external_ontology_sync"
down_revision = "20260812_merge_v313_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_ontology_sync_states",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False, server_default="wenshu"),
        sa.Column("namespace", sa.String(length=255), nullable=False),
        sa.Column("normalized_namespace", sa.String(length=255), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("remote_api_version", sa.String(length=80), nullable=True),
        sa.Column("base_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("last_applied_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("base_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("local_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("remote_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("base_checksum", sa.String(length=64), nullable=True),
        sa.Column("local_checksum", sa.String(length=64), nullable=True),
        sa.Column("remote_checksum", sa.String(length=64), nullable=True),
        sa.Column("last_diff", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("last_idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("project_id", "ontology_id", "provider", "normalized_namespace", name="uq_external_ontology_sync_scope"),
    )
    op.create_index("idx_external_ontology_sync_target", "external_ontology_sync_states", ["project_id", "target_id"])
    op.create_index("idx_external_ontology_sync_updated", "external_ontology_sync_states", ["project_id", "updated_at"])


def downgrade() -> None:
    op.drop_table("external_ontology_sync_states")
