"""问数业务域绑定：唯一键从「一人一域」扩到「一人 × 每个问数系统一域」。

背景（用户 2026-10-16 拍板，见 `docs/lessons/decisions.md` 同日条目）：

- 老口径唯一键是 ``(provider, local_user_id)``，一个本地用户在整个平台只能存一个问数域；
  客户接两套问数系统（两个 endpoint）时，后建的那套会把这行 ``endpoint`` 覆盖掉，
  前一套的域 ID 直接丢失。
- 域 ID 是**登录凭据的一部分**（新版本 Ontomato 4.0 不带 ``domainId`` 拿不到 tk），
  所以它必须按「本地用户 × 目标问数系统」存。

改动：

1. 删除旧唯一索引 ``idx_external_smartqa_domain_user`` (provider, local_user_id)；
2. 新建唯一索引 ``idx_external_smartqa_domain_scope`` (provider, endpoint, local_user_id)；
3. 新建 SSO「认人」用的``(provider, endpoint, admin_login_code)``索引
   （``admin_login_code`` 在**同一问数系统内**可能被手工加进多个域，所以不是唯一索引）。

幂等：全部用 ``if exists`` / ``if not exists``，重复执行安全（本仓库既有迁移踩过
"DuplicateTable/索引已存在导致 alembic 中断"的坑，见 `docs/lessons/bugs.md` 2026-08-31）。
"""

from alembic import op

revision = "20261016_smartqa_domain_per_endpoint"
down_revision = "20261010b_itsm_mirror_relationship"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("drop index if exists idx_external_smartqa_domain_user")
    op.execute(
        "create unique index if not exists idx_external_smartqa_domain_scope "
        "on external_smartqa_domains (provider, endpoint, local_user_id)"
    )
    op.execute(
        "create index if not exists idx_external_smartqa_domain_endpoint_code "
        "on external_smartqa_domains (provider, endpoint, admin_login_code)"
    )


def downgrade() -> None:
    op.execute("drop index if exists idx_external_smartqa_domain_endpoint_code")
    op.execute("drop index if exists idx_external_smartqa_domain_scope")
    # 回退到「一人一域」时，同一用户在多套问数系统上的绑定会撞唯一键：保留最近更新的那行，
    # 其余删除。这里显式说明取舍，避免回退时静默失败。
    op.execute(
        """
        delete from external_smartqa_domains older
        using external_smartqa_domains newer
        where older.provider = newer.provider
          and older.local_user_id = newer.local_user_id
          and older.id < newer.id
        """
    )
    op.execute(
        "create unique index if not exists idx_external_smartqa_domain_user "
        "on external_smartqa_domains (provider, local_user_id)"
    )
