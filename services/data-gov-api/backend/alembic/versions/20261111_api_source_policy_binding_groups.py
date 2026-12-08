"""Group multiple API resource bindings under one sync policy."""
from alembic import op
import sqlalchemy as sa


revision = "20261111_api_source_policy_binding_groups"
down_revision = "20261109_workbench_checks"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "api_source_sync_policies",
        sa.Column(
            "resource_binding_ids",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'::json"),
        ),
    )
    op.execute(
        "UPDATE api_source_sync_policies "
        "SET resource_binding_ids = json_build_array(resource_binding_id)"
    )
    op.alter_column(
        "api_source_sync_policies",
        "resource_binding_ids",
        server_default=None,
    )


def downgrade():
    op.drop_column("api_source_sync_policies", "resource_binding_ids")
