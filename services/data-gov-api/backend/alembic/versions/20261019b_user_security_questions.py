"""用户密保问题：无邮件/短信能力下的自助找回密码。

用户 2026-10-19 拍板：当前环境没有邮件/短信发送能力，「忘记密码」改为
「密保问题自助找回 + 管理员重置兜底」。答案只存 bcrypt 哈希，题目只存 code。

幂等：`add column if not exists`，重复执行安全。
"""

from alembic import op


revision = "20261019b_user_security_questions"
down_revision = "20261019_user_last_project"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "alter table users add column if not exists security_questions json not null default '[]'"
    )


def downgrade() -> None:
    op.execute("alter table users drop column if exists security_questions")
