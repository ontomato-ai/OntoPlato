"""用户级「最近打开的项目」：登录后自动落地项目改由服务端记忆。

用户 2026-10-19 口径：重登后不要靠浏览器缓存，也不要用 `projects.updated_at`
（会被调度器/工具/其他用户的非"打开"写入抬高）。在 `users` 上记录该用户最近一次
进入的项目 id，由 `GET /projects/entry` 决策登录落点；项目删除时外键置空，
入口自动回退到项目列表第一项（收藏优先 → 最新创建）。

幂等：`add column if not exists` + 约束/索引存在性判断，重复执行安全。
"""

from alembic import op

revision = "20261019_user_last_project"
down_revision = "20261016b_smartqa_domain_multi_per_endpoint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("alter table users add column if not exists last_project_id integer")
    op.execute(
        """
        do $$
        begin
            if not exists (
                select 1 from pg_constraint where conname = 'fk_users_last_project_id'
            ) then
                alter table users
                    add constraint fk_users_last_project_id
                    foreign key (last_project_id) references projects(id) on delete set null;
            end if;
        end
        $$;
        """
    )
    op.execute(
        "create index if not exists ix_users_last_project_id on users(last_project_id)"
    )


def downgrade() -> None:
    op.execute("drop index if exists ix_users_last_project_id")
    op.execute("alter table users drop constraint if exists fk_users_last_project_id")
    op.execute("alter table users drop column if exists last_project_id")
