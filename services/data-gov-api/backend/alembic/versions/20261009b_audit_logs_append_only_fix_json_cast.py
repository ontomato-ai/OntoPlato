"""修正审计只追加触发器：`old_value`/`new_value` 是 `json` 类型，不能用 `IS NOT DISTINCT FROM`。

背景（2026-09-30）：`20261009_audit_logs_append_only` 建的触发器里用
`NEW.old_value IS NOT DISTINCT FROM OLD.old_value` 做"除 user_id 外一字未改"的判定，
但这两列是 PostgreSQL 的 **`json`**（不是 `jsonb`），`json` 没有等值运算符 →
`ERROR: operator does not exist: json = json`。

后果（比"报错"更严重）：这条错误发生在 **BEFORE UPDATE** 触发器里，
因此**外键 ON DELETE SET NULL 产生的、本该放行的 UPDATE 也会失败** →
**删除用户会被这条触发器挡住**（回归）。

修法：把 json 列**显式转成 text** 再比较（`::text`），语义仍是"内容一字未改"，
并让放行分支恢复正常。用 CREATE OR REPLACE FUNCTION 原地替换，不动表结构。

Revision ID: 20261009b_audit_logs_append_only_fix_json_cast
Revises: 20261009_audit_logs_append_only
"""

from alembic import op

revision = "20261009b_audit_logs_append_only_fix_json_cast"
down_revision = "20261009_audit_logs_append_only"
branch_labels = None
depends_on = None


_TRIGGER_FN = """
CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger AS $$
BEGIN
    IF (TG_OP = 'DELETE') THEN
        RAISE EXCEPTION '审计日志只追加，不允许删除（等保「安全审计」要求）';
    END IF;

    IF (TG_OP = 'UPDATE') THEN
        -- 唯一放行的变更：删用户时外键 ON DELETE SET NULL 把 user_id 置空，且其余列完全未改。
        -- 注意：old_value / new_value 是 json 类型，必须先 ::text 才能比较（json 没有等值运算符）。
        IF NEW.user_id IS NULL
           AND OLD.user_id IS NOT NULL
           AND NEW.action IS NOT DISTINCT FROM OLD.action
           AND NEW.module IS NOT DISTINCT FROM OLD.module
           AND NEW.resource_type IS NOT DISTINCT FROM OLD.resource_type
           AND NEW.resource_id IS NOT DISTINCT FROM OLD.resource_id
           AND NEW.old_value::text IS NOT DISTINCT FROM OLD.old_value::text
           AND NEW.new_value::text IS NOT DISTINCT FROM OLD.new_value::text
           AND NEW.ip_address IS NOT DISTINCT FROM OLD.ip_address
           AND NEW.user_agent IS NOT DISTINCT FROM OLD.user_agent
           AND NEW.created_at IS NOT DISTINCT FROM OLD.created_at
        THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION '审计日志只追加，不允许修改（等保「安全审计」要求）';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.execute(_TRIGGER_FN)


def downgrade() -> None:
    # 回到有缺陷的版本（保留形状，便于回滚链条完整）
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger AS $$
        BEGIN
            IF (TG_OP = 'DELETE') THEN
                RAISE EXCEPTION '审计日志只追加，不允许删除（等保「安全审计」要求）';
            END IF;
            IF (TG_OP = 'UPDATE') THEN
                IF NEW.user_id IS NULL AND OLD.user_id IS NOT NULL
                   AND NEW.action IS NOT DISTINCT FROM OLD.action
                THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION '审计日志只追加，不允许修改（等保「安全审计」要求）';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
