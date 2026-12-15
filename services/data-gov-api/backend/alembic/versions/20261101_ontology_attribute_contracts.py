"""本体属性扩展：度量口径 / 派生定义 / 敏感标签 / AI 建议-人认证分离。

2026-11-01（对标 NVIDIA auto-ontology 的可借鉴项）：
- ``measure_contract``：业务度量口径（单位、行粒度、可加性、分子/分母、时间基准、
  空值行为）。此前"指标口径"只存在于文档散文里，无法被发布检查消费。
- ``derivation``：派生定义（源字段 / 表达式 / 派生类型），承载"按日汇总"这类
  周期性派生属性。
- ``sensitivity_label``：字段级敏感标签，让敏感数据进入映射与发布链路做脱敏；
  刻意不采用"敏感数据必须独立建对象"这种结构判断。
- ``origin`` / ``review_status`` / ``reviewed_by`` / ``reviewed_at``：把"AI 建议"
  与"人已认证"分开记。存量统一 ``unknown`` / ``unreviewed``——不能用 ``suggested``
  或 ``accepted`` 回填，否则会把历史资产一次性标成"待审"或"已认证"。

Revision ID: 20261101_ontology_attribute_contracts
Revises: 20261028b_structured_fact_indexes
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261101_ontology_attribute_contracts"
down_revision = "20261028b_structured_fact_indexes"
branch_labels = None
depends_on = None


def _column_names() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    try:
        return {column["name"] for column in inspector.get_columns("ontology_attributes")}
    except Exception:  # noqa: BLE001 - 表不存在时交给调用方判断
        return set()


def upgrade() -> None:
    existing = _column_names()
    if not existing:
        # 全新库由 `prepare_database_schema()`（create_all）建表，迁移不重复加列。
        return
    additions = [
        ("measure_contract", sa.Column("measure_contract", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json"))),
        ("derivation", sa.Column("derivation", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json"))),
        ("sensitivity_label", sa.Column("sensitivity_label", sa.String(50), nullable=True)),
        ("origin", sa.Column("origin", sa.String(20), nullable=False, server_default=sa.text("'unknown'"))),
        ("review_status", sa.Column("review_status", sa.String(20), nullable=False, server_default=sa.text("'unreviewed'"))),
        ("reviewed_by", sa.Column("reviewed_by", sa.Integer(), nullable=True)),
        ("reviewed_at", sa.Column("reviewed_at", sa.DateTime(), nullable=True)),
    ]
    for name, column in additions:
        if name in existing:
            continue
        op.add_column("ontology_attributes", column)


def downgrade() -> None:
    existing = _column_names()
    for name in (
        "reviewed_at",
        "reviewed_by",
        "review_status",
        "origin",
        "sensitivity_label",
        "derivation",
        "measure_contract",
    ):
        if name not in existing:
            continue
        op.drop_column("ontology_attributes", name)
