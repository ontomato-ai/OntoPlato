"""Widen relationship endpoint name columns for very long file-source identifiers.

Excel/CSV/JSON 表头与键名可能非常长，来源事实与复核队列的端点列原为
VARCHAR(255)，超长标识会导致确认写入失败。放宽到 VARCHAR(1024)，
配合文件接入流水线的确定性拦截（>1024 跳过并计入摘要）。

Revision ID: 20260838_widen_relationship_name_columns
Revises: 20260837_file_onboarding_job_indexes
Create Date: 2026-08-28
"""

import sqlalchemy as sa
from alembic import op

revision = "20260838_widen_relationship_name_columns"
down_revision = "20260837_file_onboarding_job_indexes"
branch_labels = None
depends_on = None

_NAME_COLUMNS = (
    ("source_relationship_facts", (
        "source_table_name",
        "source_field_name",
        "target_table_name",
        "target_field_name",
    )),
    ("relationship_candidate_reviews", (
        "source_table_name",
        "source_field_name",
        "target_table_name",
        "target_field_name",
    )),
)


def upgrade() -> None:
    for table_name, columns in _NAME_COLUMNS:
        for column in columns:
            op.alter_column(
                table_name,
                column,
                existing_type=sa.String(255),
                type_=sa.String(1024),
                existing_nullable=False,
            )


def downgrade() -> None:
    for table_name, columns in _NAME_COLUMNS:
        for column in columns:
            op.alter_column(
                table_name,
                column,
                existing_type=sa.String(1024),
                type_=sa.String(255),
                existing_nullable=False,
            )
