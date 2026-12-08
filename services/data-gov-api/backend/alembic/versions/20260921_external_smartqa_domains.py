"""问数系统业务域绑定表 + 数据同步默认目标系统配置项。

背景（用户 2026-09-21）：数据同步可以有**默认目标系统**（默认地址 `https://dataagent-demo.uino.cn`、
管理账号 `superAdmin`），用户免配地址/账号；本系统账号由目标系统 superAdmin 在问数侧
**自动建业务域 + 域管理员账号**并与本地用户绑定，之后从问数跳转过来能自动落到本人的项目。
（术语：没有「公网默认模式」这种说法，就是默认的目标系统。）

- `external_smartqa_domains`：本地用户 ↔ 问数业务域（一个用户一个域；问数账号 `domainId`
  是单值，所以域内多项目靠命名空间区分）。
- `system_settings` 里的 `smartqa_public.*`：默认目标系统的开关与地址/凭据，**默认关闭**，
  由「系统设置 → 参数配置 → 数据同步默认目标系统」维护（不是配置文件）。这里不预置数据行：
  缺行即「没有默认目标系统」。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260921_external_smartqa_domains"
down_revision = "20260919_knowledge_asset_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_smartqa_domains",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False, server_default="wenshu"),
        sa.Column("local_user_id", sa.Integer(), nullable=False),
        sa.Column("domain_id", sa.String(length=100), nullable=False),
        sa.Column("domain_name", sa.String(length=200), nullable=False),
        sa.Column("admin_login_code", sa.String(length=200), nullable=False),
        sa.Column("endpoint", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="active"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["local_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_external_smartqa_domain_user",
        "external_smartqa_domains",
        ["provider", "local_user_id"],
        unique=True,
    )
    op.create_index(
        "idx_external_smartqa_domain_code",
        "external_smartqa_domains",
        ["provider", "admin_login_code"],
        unique=False,
    )
    # category 索引：系统设置页按 category 读这一组配置
    op.execute(
        "create index if not exists idx_system_settings_category "
        "on system_settings (category)"
    )


def downgrade() -> None:
    op.execute("drop index if exists idx_system_settings_category")
    op.drop_index("idx_external_smartqa_domain_code", table_name="external_smartqa_domains")
    op.drop_index("idx_external_smartqa_domain_user", table_name="external_smartqa_domains")
    op.drop_table("external_smartqa_domains")
