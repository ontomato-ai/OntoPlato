"""Store API provider credentials by encrypted reference."""

from alembic import op
import sqlalchemy as sa


revision = "20260830_api_provider_credentials"
down_revision = "20260829_relationship_candidate_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "api_provider_definitions",
        sa.Column("credential_ref", sa.String(100), nullable=True),
    )
    op.create_index(
        "ix_api_provider_definitions_credential_ref",
        "api_provider_definitions",
        ["credential_ref"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_api_provider_definitions_credential_ref",
        table_name="api_provider_definitions",
    )
    op.drop_column("api_provider_definitions", "credential_ref")
