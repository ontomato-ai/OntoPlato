"""为 passthrough_records 添加 publish_logs 列，记录每次发布到目标平台的结果。

Revision ID: 20260529_passthrough_publish_logs
Create Date: 2026-05-29
"""

from alembic import op
import sqlalchemy as sa


revision = "20260529_pub_logs"
down_revision = "20260529_p0_3_core_tables"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "passthrough_records",
        sa.Column(
            "publish_logs",
            sa.JSON(),
            nullable=True,
            server_default=sa.text("'[]'::json"),
            comment="发布记录: [{time, target, success, message}]",
        ),
    )


def downgrade():
    op.drop_column("passthrough_records", "publish_logs")
