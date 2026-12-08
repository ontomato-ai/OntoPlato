"""Operational state for project-scoped compatibility jobs."""
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, String, Table, func

from app.database import Base

project_compatibility_runs = Table(
    "project_compatibility_runs", Base.metadata,
    Column("project_id", Integer, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    Column("contract", String(160), primary_key=True),
    Column("status", String(24), nullable=False),
    Column("priority", Integer, nullable=False, server_default="0"),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("lease_token", String(36)),
    Column("lease_until", DateTime(timezone=True)),
    Column("result", JSON),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Index("ix_project_compatibility_queue", "contract", "status", "priority", "updated_at"),
)
