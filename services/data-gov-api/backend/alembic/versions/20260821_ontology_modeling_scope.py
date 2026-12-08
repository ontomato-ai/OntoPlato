"""Add project-level ontology modeling source scope."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_ontology_modeling_scope"
down_revision = "20260821_project_scheduled_tasks"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "ontology_modeling_scope_states",
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("scope_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "ontology_modeling_scope_rules",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "datasource_id",
            sa.Integer(),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "table_schema_id",
            sa.Integer(),
            sa.ForeignKey("table_schemas.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("resource_key", sa.String(length=768), nullable=False),
        sa.Column("field_key", sa.String(length=512), nullable=True),
        sa.Column("directive", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "resource_snapshot",
            JSON_TYPE,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("stale_at", sa.DateTime(), nullable=True),
        sa.Column("stale_reason", sa.String(length=100), nullable=True),
        sa.Column(
            "created_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "target_type IN ('datasource', 'table', 'field')",
            name="ck_ontology_modeling_scope_target_type",
        ),
        sa.CheckConstraint(
            "directive IN ('include', 'exclude')",
            name="ck_ontology_modeling_scope_directive",
        ),
    )
    op.create_index(
        "uq_ontology_modeling_scope_active_resource",
        "ontology_modeling_scope_rules",
        ["project_id", "resource_key"],
        unique=True,
        postgresql_where=sa.text("stale_at IS NULL"),
    )
    op.create_index(
        "idx_ontology_modeling_scope_project_datasource",
        "ontology_modeling_scope_rules",
        ["project_id", "datasource_id"],
    )
    op.create_index(
        "idx_ontology_modeling_scope_stale",
        "ontology_modeling_scope_rules",
        ["project_id", "stale_at"],
    )

    op.add_column(
        "ontology_field_mappings",
        sa.Column("scope_suppressed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "ontology_field_mappings",
        sa.Column("scope_suppressed_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "ontology_field_mappings",
        sa.Column(
            "scope_suppressed_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "ontology_field_mappings",
        sa.Column("scope_suppressed_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "ontology_field_mappings",
        sa.Column("scope_suppressed_scope_hash", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    for column_name in (
        "scope_suppressed_scope_hash",
        "scope_suppressed_at",
        "scope_suppressed_by",
        "scope_suppressed_reason",
        "scope_suppressed",
    ):
        op.drop_column("ontology_field_mappings", column_name)

    op.drop_index(
        "idx_ontology_modeling_scope_stale",
        table_name="ontology_modeling_scope_rules",
    )
    op.drop_index(
        "idx_ontology_modeling_scope_project_datasource",
        table_name="ontology_modeling_scope_rules",
    )
    op.drop_index(
        "uq_ontology_modeling_scope_active_resource",
        table_name="ontology_modeling_scope_rules",
    )
    op.drop_table("ontology_modeling_scope_rules")
    op.drop_table("ontology_modeling_scope_states")
