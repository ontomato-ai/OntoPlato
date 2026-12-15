"""Distinguish on-demand source audits from publish-check sample evidence."""
from alembic import op
import sqlalchemy as sa

revision = "20261205_relation_audit_scope"
down_revision = "20261204_joint_preparation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("relationship_validation_jobs", sa.Column("check_scope", sa.String(24), nullable=False, server_default="sample"))


def downgrade():
    op.drop_column("relationship_validation_jobs", "check_scope")
