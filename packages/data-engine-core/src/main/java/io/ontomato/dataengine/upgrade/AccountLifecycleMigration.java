package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class AccountLifecycleMigration implements DataEngineMigration {
    private final JdbcTemplate jdbc;

    public AccountLifecycleMigration(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public String id() {
        return "20261218-account-lifecycle";
    }

    @Override
    public void run() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_account_lifecycle (
                    user_id varchar(1024) PRIMARY KEY REFERENCES sys_user(id) ON DELETE CASCADE,
                    expires_at timestamp with time zone,
                    idle_days integer,
                    due_at timestamp with time zone NOT NULL,
                    suspended boolean NOT NULL DEFAULT false,
                    CHECK (expires_at IS NOT NULL OR idle_days IS NOT NULL),
                    CHECK (idle_days IS NULL OR idle_days > 0)
                )
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS idx_sys_account_lifecycle_due
                ON sys_account_lifecycle (due_at) WHERE NOT suspended
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS idx_audit_log_global_security_time
                ON audit_log (operate_time DESC, id DESC) WHERE domain_id IS NULL AND bussiness = 'SECURITY'
                """);
    }
}
