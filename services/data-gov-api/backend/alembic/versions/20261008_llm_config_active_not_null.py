"""`llm_configs.is_active` 收敛为 NOT NULL DEFAULT true。

背景（2026-10-08 候选池之后）：`is_active` 现在是"该档案是不是本场景的默认"的**唯一信号**——
部分唯一索引 `uq_llm_configs_active_scene`（`scene IN (...) AND is_active`）靠它，
运行时的 `_fetch_db_config` / `get_active_config_model` 也按 `is_active == true` 取配置。
允许 NULL 就会留下一个"到底生不生效取决于读法"的模糊态：

- `WHERE is_active` / `WHERE is_active IS TRUE` 认它不生效；
- 任何写成 `is_active IS NULL OR is_active` 的宽容查询又会把它当生效，
  与真正的默认档案抢同一个场景（`uq_llm_configs_active_scene` 也不约束 NULL 行）。

本迁移：

1. 存量 NULL 统一成 **false**（"既不生效"比"意外生效"安全：误生效会静默换掉用户
   正在用的默认模型，误不生效只是少一条候选，语义确定且可人工恢复）；
2. `SET DEFAULT true` + `SET NOT NULL`，此后"生效与否"必须由服务层显式写入
   （新建档案的第一条自动成为默认，其余按候选落库）。

幂等：先探 `is_nullable`，已收敛过就只补默认值，不重复执行数据更新。
downgrade 只反向撤掉默认值与 NOT NULL（**不伪造 NULL**——NULL 是历史脏态，不是有效语义）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261008_llm_config_active_not_null"
down_revision = "20261008_llm_provider_merge"
branch_labels = None
depends_on = None


def _is_active_column(bind):
    if "llm_configs" not in set(sa.inspect(bind).get_table_names()):
        return None
    columns = {column["name"]: column for column in sa.inspect(bind).get_columns("llm_configs")}
    return columns.get("is_active")


def upgrade() -> None:
    bind = op.get_bind()
    is_active = _is_active_column(bind)
    if is_active is None:
        return

    # 默认值必须补上：模型层 `default=True` 只作用于 ORM 插入，绕过 ORM 的 SQL 插入
    # （迁移、脚本、其它服务）需要 DB 侧默认值才不会写进 NULL。
    op.execute("ALTER TABLE llm_configs ALTER COLUMN is_active SET DEFAULT true")

    if is_active.get("nullable"):
        # 先落数据再改约束：直接 SET NOT NULL 遇到存量 NULL 会整条迁移失败；
        # 而 SET DEFAULT 对已存在的 NULL 行不起作用，所以必须显式 UPDATE。
        op.execute("UPDATE llm_configs SET is_active = false WHERE is_active IS NULL")
        op.execute("ALTER TABLE llm_configs ALTER COLUMN is_active SET NOT NULL")


def downgrade() -> None:
    bind = op.get_bind()
    is_active = _is_active_column(bind)
    if is_active is None or is_active.get("nullable"):
        # 已经是可空（或列不存在）：无需回滚
        return
    op.execute("ALTER TABLE llm_configs ALTER COLUMN is_active DROP NOT NULL")
    op.execute("ALTER TABLE llm_configs ALTER COLUMN is_active DROP DEFAULT")
