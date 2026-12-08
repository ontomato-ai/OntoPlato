"""问数业务域绑定：同一问数系统上允许一个用户绑多个域。

用户 2026-10-16 追加口径：

> 一个用户在不同项目、不同的目标系统可能有多个不同的域，保存方式要能区分这几个不同。

于是存储分两级（**权威口径**，改这里前先读 `docs/integration/2026-09-21-问数业务域与默认目标系统方案.md` §8）：

1. **目标级（项目 × 目标）**：`publish_targets.config.domain_id` —— 这次同步到底落到哪个域。
   同一个项目里不同目标、不同项目的同名目标各存各的，天然隔离。
2. **用户级注册表**：`external_smartqa_domains` —— 该用户在**某套问数系统**上创建/绑定过的域。
   上一版迁移把它收紧成 (provider, endpoint, local_user_id) 唯一，等于「一套系统一个用户只能记一个域」，
   与上面的追加口径冲突（例如某项目显式用了另一个域，回头就查不到）。

本迁移把唯一键改成 **(provider, endpoint, local_user_id, domain_id)**：
同一个用户在同一套问数系统上可以有多行（多个域），但同一个域不会重复登记。

幂等：全部 `drop index if exists` / `create ... if not exists`。
"""

from alembic import op

revision = "20261016b_smartqa_domain_multi_per_endpoint"
down_revision = "20261016_smartqa_domain_per_endpoint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("drop index if exists idx_external_smartqa_domain_scope")
    op.execute(
        "create unique index if not exists idx_external_smartqa_domain_scope "
        "on external_smartqa_domains (provider, endpoint, local_user_id, domain_id)"
    )


def downgrade() -> None:
    op.execute("drop index if exists idx_external_smartqa_domain_scope")
    # 回退到「一套系统一个用户一个域」：同一 (provider, endpoint, user) 只保留最早一行。
    op.execute(
        """
        delete from external_smartqa_domains newer
        using external_smartqa_domains older
        where newer.provider = older.provider
          and newer.endpoint = older.endpoint
          and newer.local_user_id = older.local_user_id
          and newer.id > older.id
        """
    )
    op.execute(
        "create unique index if not exists idx_external_smartqa_domain_scope "
        "on external_smartqa_domains (provider, endpoint, local_user_id)"
    )
