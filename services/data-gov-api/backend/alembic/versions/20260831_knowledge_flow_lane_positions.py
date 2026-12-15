"""Persist empty-lane drag positions for knowledge flows."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260831_knowledge_flow_lane_positions"
down_revision = "20260830_api_provider_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 空泳道（无成员节点）的拖动位置：{泳道名: 垂直偏移}，默认空对象
    op.add_column(
        "knowledge_flows",
        sa.Column(
            "lane_positions_json",
            postgresql.JSON(astext_type=sa.Text()),
            server_default=sa.text("'{}'::json"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("knowledge_flows", "lane_positions_json")
