"""Add source revision, managed data batch and change-contract metadata."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260822_source_change_contract"
down_revision = "20260821_api_source_onboarding"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _json_default(value: str) -> sa.TextClause:
    return sa.text(f"'{value}'::jsonb")


def _grant_read_only_view(view_name: str) -> None:
    op.execute(f"REVOKE ALL ON public.{view_name} FROM PUBLIC")
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datagov_sync_reader') THEN
            GRANT SELECT ON public.{view_name} TO datagov_sync_reader;
          END IF;
        END
        $$
        """
    )


def upgrade() -> None:
    # Keep public.data_sync_source_rows_v1 unchanged while introducing v2.
    # Legacy identity collisions remain visible as identity_conflict rows for
    # a later managed-data repair task; this migration never deletes rows.
    op.create_table(
        "source_data_revisions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_revision_id", sa.BigInteger(), sa.ForeignKey("source_data_revisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("schema_snapshot_id", sa.Integer(), sa.ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True),
        sa.Column("content_fingerprint", sa.String(128), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("origin", sa.String(40), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="accepted"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("idx_source_data_revision_scope", "source_data_revisions", ["project_id", "datasource_id", "created_at"])
    op.create_index("idx_source_data_revision_parent", "source_data_revisions", ["parent_revision_id"])
    op.create_index("idx_source_data_revision_schema", "source_data_revisions", ["schema_snapshot_id"])
    op.create_index("idx_source_data_revision_status", "source_data_revisions", ["status"])

    op.create_table(
        "source_data_change_batches",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("batch_id", sa.String(100), nullable=False, unique=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_before_id", sa.BigInteger(), sa.ForeignKey("source_data_revisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("revision_after_id", sa.BigInteger(), sa.ForeignKey("source_data_revisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("origin", sa.String(40), nullable=False),
        sa.Column("summary", JSONB, nullable=False, server_default=_json_default("{}")),
        sa.Column("status", sa.String(32), nullable=False, server_default="committed"),
        sa.Column("release_batch_id", sa.BigInteger(), nullable=True),
        sa.Column("rollback_payload", JSONB, nullable=False, server_default=_json_default("{}")),
        sa.Column("error_payload", JSONB, nullable=False, server_default=_json_default("{}")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("idx_source_data_batch_scope", "source_data_change_batches", ["project_id", "datasource_id", "created_at"])
    op.create_index("idx_source_data_batch_status", "source_data_change_batches", ["status"])
    op.create_index("idx_source_data_batch_release", "source_data_change_batches", ["release_batch_id"])

    with op.batch_alter_table("datasource_rows") as batch:
        batch.add_column(sa.Column("row_key", sa.String(512), nullable=True))
        batch.add_column(sa.Column("row_hash", sa.String(128), nullable=True))
        batch.add_column(sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("data_revision_id", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("row_state", sa.String(24), nullable=False, server_default="active"))
        batch.add_column(sa.Column("deleted_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("source_row_ref", JSONB, nullable=False, server_default=_json_default("{}")))

    op.execute(
        """
        UPDATE datasource_rows
        SET row_key = 'legacy:' || datasource_id::text || ':' || table_name || ':' || row_index::text
        WHERE row_key IS NULL
        """
    )
    with op.batch_alter_table("datasource_rows") as batch:
        batch.alter_column("row_key", nullable=False)
        batch.create_foreign_key(
            "fk_datasource_rows_data_revision",
            "source_data_revisions",
            ["data_revision_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("idx_dr_data_revision", ["data_revision_id"])
        batch.create_index("idx_dr_state", ["datasource_id", "table_name", "row_state"])

    op.execute(
        """
        CREATE UNIQUE INDEX uq_datasource_rows_active_key
        ON datasource_rows (datasource_id, table_name, row_key)
        WHERE row_state <> 'deleted'
        """
    )
    # ``datasource_rows.row_data`` is already JSON in existing deployments.
    # Do not rewrite its physical type here: the legacy v1 read-only view
    # depends on this column and PostgreSQL refuses an ALTER TYPE while that
    # view exists. JSON and JSONB are both handled by the ORM and v2 view.

    with op.batch_alter_table("table_schemas") as batch:
        batch.add_column(sa.Column("primary_key", JSONB, nullable=False, server_default=_json_default("[]")))
        batch.add_column(sa.Column("indexes", JSONB, nullable=False, server_default=_json_default("[]")))

    schema_snapshot_columns = (
        sa.Column("resource_ref", sa.String(500), nullable=True),
        sa.Column("parent_snapshot_id", sa.Integer(), nullable=True),
        sa.Column("fingerprint", sa.String(128), nullable=True),
        sa.Column("source_position", JSONB, nullable=False, server_default=_json_default("{}")),
        sa.Column("completeness", sa.String(24), nullable=False, server_default="complete"),
        sa.Column("observation_run_id", sa.String(100), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="observed"),
    )
    with op.batch_alter_table("schema_snapshots") as batch:
        for column in schema_snapshot_columns:
            batch.add_column(column)
        batch.create_foreign_key(
            "fk_schema_snapshots_parent",
            "schema_snapshots",
            ["parent_snapshot_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("idx_schema_snapshot_resource", ["data_source_id", "resource_ref"])
        batch.create_index("idx_schema_snapshot_fingerprint", ["fingerprint"])
        batch.create_index("idx_schema_snapshot_observation_run", ["observation_run_id"])
        batch.create_index("idx_schema_snapshot_completeness", ["completeness"])
        batch.create_index("idx_schema_snapshot_status", ["status"])

    with op.batch_alter_table("data_sources") as batch:
        batch.add_column(sa.Column("current_schema_snapshot_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("accepted_schema_snapshot_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("current_data_revision_id", sa.BigInteger(), nullable=True))
        batch.create_index("idx_datasource_current_schema_snapshot", ["current_schema_snapshot_id"])
        batch.create_index("idx_datasource_accepted_schema_snapshot", ["accepted_schema_snapshot_id"])
        batch.create_index("idx_datasource_current_data_revision", ["current_data_revision_id"])
        batch.create_foreign_key("fk_datasource_current_schema_snapshot", "schema_snapshots", ["current_schema_snapshot_id"], ["id"], ondelete="SET NULL")
        batch.create_foreign_key("fk_datasource_accepted_schema_snapshot", "schema_snapshots", ["accepted_schema_snapshot_id"], ["id"], ondelete="SET NULL")
        batch.create_foreign_key("fk_datasource_current_data_revision", "source_data_revisions", ["current_data_revision_id"], ["id"], ondelete="SET NULL")

    with op.batch_alter_table("schema_changes") as batch:
        batch.add_column(sa.Column("event_id", sa.String(128), nullable=True))
        batch.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))
        batch.add_column(sa.Column("old_value", JSONB, nullable=True))
        batch.add_column(sa.Column("new_value", JSONB, nullable=True))
        batch.add_column(sa.Column("snapshot_before_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("snapshot_after_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("fingerprint_before", sa.String(128), nullable=True))
        batch.add_column(sa.Column("fingerprint_after", sa.String(128), nullable=True))
        batch.add_column(sa.Column("compatibility_class", sa.String(32), nullable=True))
        batch.add_column(sa.Column("impact_status", sa.String(32), nullable=True))
        batch.add_column(sa.Column("impact_payload", JSONB, nullable=False, server_default=_json_default("{}")))
        batch.add_column(sa.Column("policy_revision", sa.String(128), nullable=True))
        batch.add_column(sa.Column("policy_decision", sa.String(32), nullable=True))
        batch.add_column(sa.Column("approval_payload", JSONB, nullable=False, server_default=_json_default("{}")))
        batch.add_column(sa.Column("applied_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("failed_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("failure_payload", JSONB, nullable=False, server_default=_json_default("{}")))
        batch.add_column(sa.Column("batch_id", sa.String(100), nullable=True))
        batch.create_index("idx_schema_change_event", ["event_id"])
        batch.create_index("idx_schema_change_idempotency", ["idempotency_key"], unique=True)
        batch.create_index("idx_schema_change_compatibility", ["compatibility_class"])
        batch.create_index("idx_schema_change_impact", ["impact_status"])
        batch.create_index("idx_schema_change_batch", ["batch_id"])
        batch.create_foreign_key("fk_schema_change_before_snapshot", "schema_snapshots", ["snapshot_before_id"], ["id"], ondelete="SET NULL")
        batch.create_foreign_key("fk_schema_change_after_snapshot", "schema_snapshots", ["snapshot_after_id"], ["id"], ondelete="SET NULL")

    with op.batch_alter_table("cdc_events") as batch:
        batch.add_column(sa.Column("batch_id", sa.String(100), nullable=True))
        batch.add_column(sa.Column("dedupe_key", sa.String(128), nullable=True))
        batch.add_column(sa.Column("source_position", JSONB, nullable=False, server_default=_json_default("{}")))
        batch.add_column(sa.Column("schema_snapshot_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("origin", sa.String(40), nullable=False, server_default="external_cdc"))
        batch.add_column(sa.Column("processing_status", sa.String(24), nullable=False, server_default="pending"))
        batch.create_index("idx_cdc_event_batch", ["batch_id"])
        batch.create_index("idx_cdc_event_dedupe", ["dedupe_key"], unique=True)
        batch.create_index("idx_cdc_event_schema_snapshot", ["schema_snapshot_id"])
        batch.create_index("idx_cdc_event_origin_status", ["origin", "processing_status"])
        batch.create_foreign_key("fk_cdc_event_schema_snapshot", "schema_snapshots", ["schema_snapshot_id"], ["id"], ondelete="SET NULL")

    op.execute(
        """
        CREATE VIEW public.data_sync_source_rows_v2
        WITH (security_barrier = true)
        AS
        SELECT source.project_id,
               source_row.datasource_id,
               source.type AS datasource_type,
               source_row.table_name,
               source_row.row_key,
               source_row.row_index,
               source_row.row_data,
               source_row.row_hash,
               source_row.row_version,
               source_row.data_revision_id,
               source_row.row_state
        FROM public.datasource_rows AS source_row
        JOIN public.data_sources AS source
          ON source.id = source_row.datasource_id
        """
    )
    _grant_read_only_view("data_sync_source_rows_v2")


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS public.data_sync_source_rows_v2")
    with op.batch_alter_table("cdc_events") as batch:
        batch.drop_constraint("fk_cdc_event_schema_snapshot", type_="foreignkey")
        for name in ("batch_id", "dedupe_key", "source_position", "schema_snapshot_id", "origin", "processing_status"):
            batch.drop_column(name)
    with op.batch_alter_table("schema_changes") as batch:
        batch.drop_constraint("fk_schema_change_before_snapshot", type_="foreignkey")
        batch.drop_constraint("fk_schema_change_after_snapshot", type_="foreignkey")
        for name in ("event_id", "idempotency_key", "old_value", "new_value", "snapshot_before_id", "snapshot_after_id", "fingerprint_before", "fingerprint_after", "compatibility_class", "impact_status", "impact_payload", "policy_revision", "policy_decision", "approval_payload", "applied_at", "failed_at", "failure_payload", "batch_id"):
            batch.drop_column(name)
    with op.batch_alter_table("schema_snapshots") as batch:
        batch.drop_constraint("fk_schema_snapshots_parent", type_="foreignkey")
        for name in ("resource_ref", "parent_snapshot_id", "fingerprint", "source_position", "completeness", "observation_run_id", "status"):
            batch.drop_column(name)
    with op.batch_alter_table("data_sources") as batch:
        batch.drop_constraint("fk_datasource_current_schema_snapshot", type_="foreignkey")
        batch.drop_constraint("fk_datasource_accepted_schema_snapshot", type_="foreignkey")
        batch.drop_constraint("fk_datasource_current_data_revision", type_="foreignkey")
        batch.drop_column("current_schema_snapshot_id")
        batch.drop_column("accepted_schema_snapshot_id")
        batch.drop_column("current_data_revision_id")
    op.execute("DROP INDEX IF EXISTS uq_datasource_rows_active_key")
    with op.batch_alter_table("datasource_rows") as batch:
        batch.drop_constraint("fk_datasource_rows_data_revision", type_="foreignkey")
        for name in ("row_key", "row_hash", "row_version", "data_revision_id", "row_state", "deleted_at", "source_row_ref"):
            batch.drop_column(name)
    with op.batch_alter_table("table_schemas") as batch:
        batch.drop_column("primary_key")
        batch.drop_column("indexes")
    op.drop_table("source_data_change_batches")
    op.drop_table("source_data_revisions")
