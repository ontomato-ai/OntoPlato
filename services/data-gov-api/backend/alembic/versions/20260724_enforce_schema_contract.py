"""enforce current PostgreSQL type and foreign-key contract

Revision ID: 20260724_schema_contract
Revises: 20260724_schema_reconcile
Create Date: 2026-07-24 16:30:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260724_schema_contract"
down_revision = "20260724_schema_reconcile"
branch_labels = None
depends_on = None


_BIGINT_COLUMNS = (
    ("project_token_usage", "request_tokens"),
    ("project_token_usage", "response_tokens"),
    ("project_token_usage", "total_tokens"),
    ("system_token_usage", "total_tokens"),
)


def _replace_foreign_key(
    *,
    constraint_name: str,
    source_table: str,
    source_columns: tuple[str, ...],
    target_table: str,
    target_columns: tuple[str, ...],
    ondelete: str | None = None,
) -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for constraint in inspector.get_foreign_keys(source_table):
        if tuple(constraint.get("constrained_columns") or ()) == source_columns:
            op.drop_constraint(constraint["name"], source_table, type_="foreignkey")
    op.create_foreign_key(
        constraint_name,
        source_table,
        target_table,
        list(source_columns),
        list(target_columns),
        ondelete=ondelete,
    )


def _set_not_null(table_name: str, column_name: str, fill_sql: str | None = None) -> None:
    if fill_sql is not None:
        op.execute(
            sa.text(
                f'UPDATE "{table_name}" SET "{column_name}"={fill_sql} '
                f'WHERE "{column_name}" IS NULL'
            )
        )
    op.alter_column(table_name, column_name, nullable=False)


def upgrade() -> None:
    for table_name, column_name in _BIGINT_COLUMNS:
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            postgresql_using=f'"{column_name}"::bigint',
        )

    op.alter_column(
        "release_batches",
        "namespace_name",
        existing_type=sa.String(length=100),
        type_=sa.String(length=255),
    )

    # Nullable references keep the row and clear an invalid historical pointer.
    op.execute(
        "UPDATE file_chunks AS child SET file_id=NULL "
        "WHERE file_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM files AS parent WHERE parent.file_id=child.file_id)"
    )
    op.execute(
        "UPDATE conversation_attachments AS child SET file_id=NULL "
        "WHERE file_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM files AS parent WHERE parent.file_id=child.file_id)"
    )
    op.execute(
        "UPDATE model_objects AS child SET created_by=NULL "
        "WHERE created_by IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM users AS parent WHERE parent.id=child.created_by)"
    )
    op.execute(
        "UPDATE model_relationships AS child SET created_by=NULL "
        "WHERE created_by IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM users AS parent WHERE parent.id=child.created_by)"
    )
    op.execute(
        "UPDATE ontology_decisions AS child SET modified_by=NULL "
        "WHERE modified_by IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM users AS parent WHERE parent.id=child.modified_by)"
    )
    op.execute(
        "UPDATE ontology_validation_reports AS child SET ontology_id=NULL "
        "WHERE ontology_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM ontology_models AS parent WHERE parent.id=child.ontology_id)"
    )
    op.execute(
        "UPDATE ontology_versions AS child SET published_by=NULL "
        "WHERE published_by IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM users AS parent WHERE parent.id=child.published_by)"
    )

    # A decision or validation report without its modeling task has no valid owner.
    op.execute(
        "DELETE FROM ontology_decisions AS child WHERE NOT EXISTS "
        "(SELECT 1 FROM modeling_tasks AS parent WHERE parent.task_id=child.task_id)"
    )
    op.execute(
        "DELETE FROM ontology_validation_reports AS child WHERE NOT EXISTS "
        "(SELECT 1 FROM modeling_tasks AS parent WHERE parent.task_id=child.task_id)"
    )
    op.execute("DELETE FROM datasource_rows WHERE datasource_id IS NULL")
    op.execute("DELETE FROM ontology_versions WHERE ontology_id IS NULL")

    _set_not_null("data_sources", "created_at", "now()")
    _set_not_null("data_sources", "updated_at", "now()")
    _set_not_null("datasource_rows", "datasource_id")
    _set_not_null("ontology_versions", "ontology_id")
    _set_not_null("project_members", "is_favorite", "false")
    _set_not_null("projects", "created_at", "now()")
    _set_not_null("projects", "updated_at", "now()")

    _replace_foreign_key(
        constraint_name="fk_conversation_attachments_file_id_files",
        source_table="conversation_attachments",
        source_columns=("file_id",),
        target_table="files",
        target_columns=("file_id",),
        ondelete="SET NULL",
    )

    _replace_foreign_key(
        constraint_name="fk_file_chunks_file_id_files",
        source_table="file_chunks",
        source_columns=("file_id",),
        target_table="files",
        target_columns=("file_id",),
    )
    _replace_foreign_key(
        constraint_name="fk_model_objects_created_by_users",
        source_table="model_objects",
        source_columns=("created_by",),
        target_table="users",
        target_columns=("id",),
        ondelete="SET NULL",
    )
    _replace_foreign_key(
        constraint_name="fk_model_relationships_created_by_users",
        source_table="model_relationships",
        source_columns=("created_by",),
        target_table="users",
        target_columns=("id",),
        ondelete="SET NULL",
    )
    _replace_foreign_key(
        constraint_name="fk_ontology_decisions_modified_by_users",
        source_table="ontology_decisions",
        source_columns=("modified_by",),
        target_table="users",
        target_columns=("id",),
        ondelete="SET NULL",
    )
    _replace_foreign_key(
        constraint_name="fk_ontology_decisions_task_id_modeling_tasks",
        source_table="ontology_decisions",
        source_columns=("task_id",),
        target_table="modeling_tasks",
        target_columns=("task_id",),
        ondelete="CASCADE",
    )
    _replace_foreign_key(
        constraint_name="fk_validation_reports_ontology_id_models",
        source_table="ontology_validation_reports",
        source_columns=("ontology_id",),
        target_table="ontology_models",
        target_columns=("id",),
        ondelete="SET NULL",
    )
    _replace_foreign_key(
        constraint_name="fk_validation_reports_task_id_modeling_tasks",
        source_table="ontology_validation_reports",
        source_columns=("task_id",),
        target_table="modeling_tasks",
        target_columns=("task_id",),
        ondelete="CASCADE",
    )
    _replace_foreign_key(
        constraint_name="fk_ontology_versions_published_by_users",
        source_table="ontology_versions",
        source_columns=("published_by",),
        target_table="users",
        target_columns=("id",),
        ondelete="SET NULL",
    )


def downgrade() -> None:
    raise RuntimeError("20260724_schema_contract is an irreversible schema cleanup")
