"""Add structured ontology Action and Function declarations."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260820_ontology_capabilities"
down_revision = "20260820_api_source_provider_identity"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def _create_capability_table(table_name: str, key_name: str, columns: list[sa.Column]) -> None:
    op.create_table(
        table_name,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.Integer(), sa.ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False),
        sa.Column(key_name, sa.String(length=200), nullable=False),
        sa.Column("name_zh", sa.String(length=200), nullable=False),
        sa.Column("name_en", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        *columns,
        sa.Column("status", sa.String(length=50), nullable=False, server_default="draft"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("ontology_id", key_name, name=f"uq_{table_name[:-1]}_key"),
    )
    op.create_index(f"idx_{table_name}_project", table_name, ["project_id"])
    op.create_index(f"idx_{table_name}_ontology", table_name, ["ontology_id"])
    op.create_index(f"idx_{table_name}_entity", table_name, ["entity_id"])


def upgrade() -> None:
    _create_capability_table(
        "ontology_actions",
        "action_key",
        [
            sa.Column("input_schema", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("preconditions", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("effects", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("permission_policy", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("execution_binding", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("risk_level", sa.String(length=20), nullable=False, server_default="medium"),
            sa.Column("requires_confirmation", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        ],
    )
    _create_capability_table(
        "ontology_functions",
        "function_key",
        [
            sa.Column("input_schema", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("output_schema", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("expression", sa.Text(), nullable=True),
            sa.Column("purity", sa.String(length=30), nullable=False, server_default="pure"),
            sa.Column("data_scope", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("permission_policy", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("execution_binding", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        ],
    )


def downgrade() -> None:
    for table_name in ("ontology_functions", "ontology_actions"):
        op.drop_index(f"idx_{table_name}_entity", table_name=table_name)
        op.drop_index(f"idx_{table_name}_ontology", table_name=table_name)
        op.drop_index(f"idx_{table_name}_project", table_name=table_name)
        op.drop_table(table_name)
