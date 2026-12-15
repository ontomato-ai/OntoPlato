"""Record the release batch that committed an API source checkpoint."""

from alembic import op
import sqlalchemy as sa


revision = "20260813_api_source_checkpoint_batch"
down_revision = "20260813_ontology_release_kind_semantics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "api_source_checkpoints",
        sa.Column("committed_batch_id", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("api_source_checkpoints", "committed_batch_id")
