"""Add universal API source synchronization control-plane state."""

from alembic import op
import sqlalchemy as sa


revision = "20260813_api_source_sync"
down_revision = "20260812_ontology_release_candidates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("datasource_secrets",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("secret_ref", sa.String(100), nullable=False, unique=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True, unique=True),
        sa.Column("connector_key", sa.String(100), nullable=False),
        sa.Column("encrypted_payload", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_datasource_secrets_secret_ref", "datasource_secrets", ["secret_ref"], unique=True)
    op.create_index("ix_datasource_secrets_project_id", "datasource_secrets", ["project_id"])
    op.create_table("api_source_resource_bindings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector_key", sa.String(100), nullable=False),
        sa.Column("connector_version", sa.String(50), nullable=False),
        sa.Column("remote_resource_id", sa.String(500), nullable=False),
        sa.Column("resource_name", sa.String(500), nullable=False),
        sa.Column("schema_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("schema_fingerprint", sa.String(128), nullable=True),
        sa.Column("capability_report", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(32), nullable=False, server_default="ready"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("datasource_id", "remote_resource_id", name="uq_api_source_binding_resource"),
    )
    op.create_index("ix_api_source_resource_bindings_project_id", "api_source_resource_bindings", ["project_id"])
    op.create_index("ix_api_source_resource_bindings_datasource_id", "api_source_resource_bindings", ["datasource_id"])
    op.create_table("api_source_sync_policies",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("resource_binding_id", sa.Integer(), sa.ForeignKey("api_source_resource_bindings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False), sa.Column("status", sa.String(40), nullable=False, server_default="paused"),
        sa.Column("cron_expression", sa.String(100), nullable=False), sa.Column("timezone", sa.String(100), nullable=False, server_default="Asia/Shanghai"),
        sa.Column("next_run_at", sa.DateTime(), nullable=True), sa.Column("read_mode", sa.String(32), nullable=False, server_default="incremental"),
        sa.Column("overlap_seconds", sa.Integer(), nullable=False, server_default="300"), sa.Column("safety_delay_seconds", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("inventory_cron", sa.String(100), nullable=True), sa.Column("delete_missing_confirmations", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("delete_max_count", sa.Integer(), nullable=False, server_default="1000"), sa.Column("delete_max_ratio", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("full_mirror", sa.Boolean(), nullable=False, server_default=sa.text("false")), sa.Column("target_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("namespace_id", sa.Integer(), nullable=True), sa.Column("mapping_release_candidate_id", sa.Integer(), nullable=True),
        sa.Column("blocked_reason", sa.Text(), nullable=True), sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")), sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_api_source_sync_policies_project_id", "api_source_sync_policies", ["project_id"])
    op.create_index("ix_api_source_sync_policies_resource_binding_id", "api_source_sync_policies", ["resource_binding_id"])
    op.create_index("ix_api_source_sync_policies_status", "api_source_sync_policies", ["status"])
    op.create_index("ix_api_source_sync_policies_next_run_at", "api_source_sync_policies", ["next_run_at"])
    op.create_table("api_source_checkpoints",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True), sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("api_source_sync_policies.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("committed_version", sa.Integer(), nullable=False, server_default="0"), sa.Column("committed_cursor", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("candidate_cursor", sa.JSON(), nullable=True), sa.Column("candidate_batch_id", sa.BigInteger(), nullable=True), sa.Column("committed_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_api_source_checkpoints_project_id", "api_source_checkpoints", ["project_id"])
    op.create_table("api_source_record_inventory",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True), sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("resource_binding_id", sa.Integer(), sa.ForeignKey("api_source_resource_bindings.id", ondelete="CASCADE"), nullable=False), sa.Column("record_id", sa.String(1000), nullable=False),
        sa.Column("payload_hash", sa.String(128), nullable=True), sa.Column("state", sa.String(32), nullable=False, server_default="active"), sa.Column("missing_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")), sa.Column("last_seen_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")), sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("resource_binding_id", "record_id", name="uq_api_source_inventory_record"),
    )
    op.create_index("ix_api_source_record_inventory_project_id", "api_source_record_inventory", ["project_id"])
    op.create_index("idx_api_source_inventory_state", "api_source_record_inventory", ["resource_binding_id", "state"])
    op.create_table("api_source_record_lineage",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True), sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("resource_binding_id", sa.Integer(), sa.ForeignKey("api_source_resource_bindings.id", ondelete="CASCADE"), nullable=False), sa.Column("source_record_id", sa.String(1000), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=False), sa.Column("contribution_type", sa.String(32), nullable=False), sa.Column("target_identity", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"), sa.Column("release_batch_id", sa.BigInteger(), nullable=False), sa.Column("retired_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_api_source_record_lineage_project_id", "api_source_record_lineage", ["project_id"])
    op.create_index("idx_api_source_lineage_record", "api_source_record_lineage", ["resource_binding_id", "source_record_id", "status"])
    op.create_table("api_source_sync_dispatches",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True), sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("api_source_sync_policies.id", ondelete="CASCADE"), nullable=False), sa.Column("scheduled_for", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"), sa.Column("release_batch_id", sa.BigInteger(), nullable=True), sa.Column("window", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("release_payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_until", sa.DateTime(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True), sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")), sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("policy_id", "scheduled_for", name="uq_api_source_dispatch_schedule"),
    )
    op.create_index("ix_api_source_sync_dispatches_project_id", "api_source_sync_dispatches", ["project_id"])
    op.create_index("ix_api_source_sync_dispatches_policy_id", "api_source_sync_dispatches", ["policy_id"])
    op.create_index("ix_api_source_sync_dispatches_lease_until", "api_source_sync_dispatches", ["lease_until"])


def downgrade() -> None:
    for table in ("api_source_sync_dispatches", "api_source_record_lineage", "api_source_record_inventory", "api_source_checkpoints", "api_source_sync_policies", "api_source_resource_bindings", "datasource_secrets"):
        op.drop_table(table)
