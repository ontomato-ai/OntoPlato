"""Durable, project-scoped input snapshots and independently delivered extraction groups."""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from app.database import Base
from app.time_utils import utc_now


class JointPreparationRun(Base):
    __tablename__ = 'joint_preparation_runs'
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
    actor_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'))
    idempotency_key = Column(String(128), nullable=False)
    request_hash = Column(String(64), nullable=False)
    request = Column(JSONB, nullable=False)
    status = Column(String(16), nullable=False)
    snapshot = Column(JSONB)
    error = Column(Text)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now)
    last_dispatched_at = Column(DateTime)
    __table_args__ = (UniqueConstraint('project_id', 'idempotency_key', name='uq_joint_preparation_idempotency'),
                      Index('ix_joint_preparation_dispatch', 'status', 'last_dispatched_at'))


class JointPreparationGroup(Base):
    __tablename__ = 'joint_preparation_groups'
    run_id = Column(Integer, ForeignKey('joint_preparation_runs.id', ondelete='CASCADE'), primary_key=True)
    group_id = Column(String(64), primary_key=True)
    group_key = Column(JSONB, nullable=False)
    payload = Column(JSONB, nullable=False)
    status = Column(String(16), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    error = Column(Text)
    delivery = Column(JSONB)
    __table_args__ = (Index('ix_joint_groups_claim', 'run_id', 'status', 'group_id'),)
