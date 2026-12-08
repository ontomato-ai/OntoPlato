"""Add governance anchors and runtime feedback to ontology capabilities."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260822_ontology_capability_anchors"
down_revision = "20260822_quality_run_finding_snapshot_integrity"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    for table_name in ("ontology_actions", "ontology_functions"):
        op.add_column(
            table_name,
            sa.Column("capability_anchor", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        )
        op.add_column(
            table_name,
            sa.Column("capability_evidence", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        )
        op.add_column(
            table_name,
            sa.Column("runtime_feedback", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        )


def downgrade() -> None:
    for table_name in ("ontology_functions", "ontology_actions"):
        op.drop_column(table_name, "runtime_feedback")
        op.drop_column(table_name, "capability_evidence")
        op.drop_column(table_name, "capability_anchor")
