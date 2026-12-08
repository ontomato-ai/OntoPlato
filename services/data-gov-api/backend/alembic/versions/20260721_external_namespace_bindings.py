"""add external namespace bindings and SSO entry context

Revision ID: 20260721_external_namespace_bindings
Revises: 20260720_remove_ai_evaluation_center
Create Date: 2026-07-21 23:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260721_external_namespace_bindings"
down_revision = "20260720_remove_ai_evaluation_center"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_namespace_bindings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("namespace", sa.String(length=100), nullable=False),
        sa.Column("normalized_namespace", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("bound_by", sa.Integer(), nullable=True),
        sa.Column("bound_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.CheckConstraint("status in ('active', 'disabled')", name="ck_external_namespace_binding_status"),
        sa.ForeignKeyConstraint(["bound_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "normalized_namespace",
            name="uq_external_namespace_binding_provider_namespace",
        ),
    )
    op.create_index(
        "idx_external_namespace_binding_project",
        "external_namespace_bindings",
        ["project_id"],
    )
    op.create_index(
        "idx_external_namespace_binding_status",
        "external_namespace_bindings",
        ["status"],
    )
    op.add_column("sso_tickets", sa.Column("entry_type", sa.String(length=50), nullable=True))
    op.add_column("sso_tickets", sa.Column("namespace", sa.String(length=100), nullable=True))
    op.add_column("sso_tickets", sa.Column("normalized_namespace", sa.String(length=100), nullable=True))
    op.add_column("sso_tickets", sa.Column("class_path", sa.String(length=300), nullable=True))
    op.add_column("sso_tickets", sa.Column("class_name", sa.String(length=200), nullable=True))
    op.add_column("sso_tickets", sa.Column("entry_context_id", sa.String(length=128), nullable=True))
    op.add_column("sso_tickets", sa.Column("entry_context_expires_at", sa.DateTime(), nullable=True))
    op.create_index(
        "uq_sso_ticket_entry_context_id",
        "sso_tickets",
        ["entry_context_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_sso_ticket_entry_context_id", table_name="sso_tickets")
    for column_name in (
        "entry_context_expires_at",
        "entry_context_id",
        "class_name",
        "class_path",
        "normalized_namespace",
        "namespace",
        "entry_type",
    ):
        op.drop_column("sso_tickets", column_name)
    op.drop_index("idx_external_namespace_binding_status", table_name="external_namespace_bindings")
    op.drop_index("idx_external_namespace_binding_project", table_name="external_namespace_bindings")
    op.drop_table("external_namespace_bindings")
