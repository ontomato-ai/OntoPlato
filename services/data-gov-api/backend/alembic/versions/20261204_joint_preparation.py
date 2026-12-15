"""Durable extraction preparation runs and independent business groups."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '20261204_joint_preparation'
down_revision = '20261203_rel_validate_jobs'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('joint_preparation_runs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('idempotency_key', sa.String(128), nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False), sa.Column('request', JSONB(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False), sa.Column('snapshot', JSONB()), sa.Column('error', sa.Text()),
        sa.Column('created_at', sa.DateTime(), nullable=False), sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('last_dispatched_at', sa.DateTime()),
        sa.UniqueConstraint('project_id', 'idempotency_key', name='uq_joint_preparation_idempotency'))
    op.create_index('ix_joint_preparation_dispatch', 'joint_preparation_runs', ['status', 'last_dispatched_at'])
    op.create_table('joint_preparation_groups',
        sa.Column('run_id', sa.Integer(), sa.ForeignKey('joint_preparation_runs.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('group_id', sa.String(64), primary_key=True), sa.Column('group_key', JSONB(), nullable=False),
        sa.Column('payload', JSONB(), nullable=False), sa.Column('status', sa.String(16), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False), sa.Column('error', sa.Text()), sa.Column('delivery', JSONB()))
    op.create_index('ix_joint_groups_claim', 'joint_preparation_groups', ['run_id','status','group_id'])


def downgrade():
    op.drop_table('joint_preparation_groups')
    op.drop_table('joint_preparation_runs')
