"""Persist relationship validation jobs."""
from alembic import op
import sqlalchemy as sa

revision = '20261203_rel_validate_jobs'
down_revision = '20261201_merge_delivery'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'relationship_validation_jobs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('relationship_id', sa.Integer(), sa.ForeignKey('ontology_relationships.id', ondelete='CASCADE'), nullable=False),
        sa.Column('relationship_version', sa.DateTime()),
        sa.Column('relationship_fingerprint', sa.String(64), nullable=False),
        sa.Column('mapping_fingerprint', sa.String(64), nullable=False),
        sa.Column('source_fingerprint', sa.String(64), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('reason', sa.String(48)),
        sa.Column('attempt', sa.Integer(), nullable=False),
        sa.Column('result', sa.JSON()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('started_at', sa.DateTime()),
        sa.Column('finished_at', sa.DateTime()),
        sa.CheckConstraint("status IN ('queued','running','completed','failed','stale')", name='ck_relationship_validation_job_status'),
    )
    op.create_index('ix_relationship_validation_job_latest', 'relationship_validation_jobs', ['relationship_id', 'id'])
    op.create_index('ix_relationship_validation_job_dispatch', 'relationship_validation_jobs', ['status', 'updated_at'])


def downgrade():
    op.drop_table('relationship_validation_jobs')
