"""Merge the data-sync performance branch with the knowledge object actions branch.

Two concurrent sessions branched from 20260832_knowledge_flow_participants:
- 20260833_source_view_planner_flatten -> 20260834_consolidate_datasource_rows_indexes
  (data-sync data-plane performance hardening)
- 20260833_knowledge_object_actions (candidate object actions from business flows)

This empty merge revision rejoins the two heads so ``alembic upgrade head``
stays a single deterministic target.

Revision ID: 20260835_merge_knowledge_actions_and_consolidation
Revises: 20260833_knowledge_object_actions, 20260834_consolidate_datasource_rows_indexes
Create Date: 2026-08-28
"""

from alembic import op


revision = "20260835_merge_knowledge_actions_and_consolidation"
down_revision = (
    "20260833_knowledge_object_actions",
    "20260834_consolidate_datasource_rows_indexes",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
