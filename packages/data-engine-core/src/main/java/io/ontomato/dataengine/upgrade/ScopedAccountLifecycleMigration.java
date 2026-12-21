package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class ScopedAccountLifecycleMigration implements DataEngineMigration {
    private final JdbcTemplate jdbc;
    public ScopedAccountLifecycleMigration(JdbcTemplate jdbc) { this.jdbc = jdbc; }
    @Override public String id() { return "20261220-scoped-account-lifecycle"; }

    @Override public void run() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_member_lifecycle (
                    membership_id varchar(1024) PRIMARY KEY REFERENCES sys_domain_membership(id) ON DELETE CASCADE,
                    expires_at timestamptz,
                    idle_days integer CHECK (idle_days > 0),
                    due_at timestamptz NOT NULL,
                    CHECK (expires_at IS NOT NULL OR idle_days IS NOT NULL)
                )
                """);
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_service_key_lifecycle (
                    key_id varchar(1024) PRIMARY KEY REFERENCES sys_api_key(id) ON DELETE CASCADE,
                    expires_at timestamptz NOT NULL
                )
                """);
    }
}
