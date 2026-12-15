"""合并标准同步值契约与 API 策略分组两条独立迁移历史。"""

revision = "20261111_merge_sync_heads"
down_revision = (
    "20261111_sync_value_binding",
    "20261111_api_source_policy_binding_groups",
)
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
