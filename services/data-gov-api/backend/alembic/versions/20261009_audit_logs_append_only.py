"""审计日志只追加（等保「安全审计」）：外键改 SET NULL + 触发器禁止 UPDATE/DELETE。

背景（2026-09-30）：`User.audit_logs` 关系原来带 `cascade="all, delete-orphan"` —— 删除用户会被 ORM
**连带删除他的审计日志**，等于抹掉操作痕迹；数据库层也没有任何东西拦住 `UPDATE/DELETE audit_logs`。

本迁移把"审计只追加"从口头约定变成**数据库不变量**：

1. `audit_logs.user_id` 外键改为 `ON DELETE SET NULL`：删除用户时**保留审计记录**，只把 user_id 置空；
2. 建触发器 `audit_logs_append_only`：
   - `DELETE` 一律拒绝；
   - `UPDATE` 一律拒绝，**唯一例外**是"删用户导致 user_id 由非空变为 NULL"且其余列一字未改
     （这是第 1 条外键动作自身产生的变更，必须放行，否则删用户会失败）。

说明：触发器是**始终生效**的安全网。应用侧本来只 INSERT 审计记录（审计 API 只有 GET），
若确实需要按保留期清理历史审计，需要先显式删除该触发器（属于有意的例外操作，不要静默绕过）。

Revision ID: 20261009_audit_logs_append_only
Revises: 20261008_llm_provider_credential_fingerprint
"""

from alembic import op

revision = "20261009_audit_logs_append_only"
down_revision = "20261008_llm_provider_credential_fingerprint"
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
        IF NEW.user_id IS NULL
           AND OLD.user_id IS NOT NULL
           AND NEW.action IS NOT DISTINCT FROM OLD.action
           AND NEW.module IS NOT DISTINCT FROM OLD.module
           AND NEW.resource_type IS NOT DISTINCT FROM OLD.resource_type
           AND NEW.resource_id IS NOT DISTINCT FROM OLD.resource_id
           AND NEW.old_value IS NOT DISTINCT FROM OLD.old_value
           AND NEW.new_value IS NOT DISTINCT FROM OLD.new_value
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

_TRIGGER = """
DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs;
CREATE TRIGGER trg_audit_logs_append_only
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only();
"""


def upgrade() -> None:
    # 1) 外键改为 ON DELETE SET NULL（删用户保留审计痕迹）
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS audit_logs_user_id_fkey;")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_user_id_fkey "
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL;"
    )

    # 2) 只追加触发器
    op.execute(_TRIGGER_FN)
    op.execute(_TRIGGER)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs;")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_append_only();")
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS audit_logs_user_id_fkey;")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_user_id_fkey "
        "FOREIGN KEY (user_id) REFERENCES users(id);"
    )
