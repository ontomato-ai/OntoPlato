"""Schedule metadata reviews for the latest saved source relationship checks."""
from alembic import op
import sqlalchemy as sa

revision = "20261205_relation_review"
down_revision = "20261205_relation_audit_scope"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("relationship_validation_jobs", sa.Column("review_after", sa.DateTime()))
    op.create_index("ix_relationship_validation_jobs_review_after", "relationship_validation_jobs", ["review_after"])
    op.execute("""UPDATE relationship_validation_jobs SET review_after = CURRENT_TIMESTAMP
                  WHERE id IN (SELECT max(id) FROM relationship_validation_jobs
                               WHERE check_scope = 'sample' GROUP BY relationship_id)""")


def downgrade():
    op.drop_index("ix_relationship_validation_jobs_review_after", table_name="relationship_validation_jobs")
    op.drop_column("relationship_validation_jobs", "review_after")
