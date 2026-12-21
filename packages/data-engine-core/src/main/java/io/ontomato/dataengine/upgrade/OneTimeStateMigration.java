package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class OneTimeStateMigration implements DataEngineMigration {
    private final JdbcTemplate jdbc;

    public OneTimeStateMigration(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override public String id() { return "20261220-one-time-state"; }

    @Override public void run() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_one_time_state (
                    key_digest varchar(64) PRIMARY KEY,
                    purpose text NOT NULL,
                    binding text NOT NULL,
                    payload text NOT NULL,
                    expires_at timestamptz NOT NULL
                )
                """);
        jdbc.execute("CREATE INDEX IF NOT EXISTS idx_sys_one_time_state_expiry ON sys_one_time_state(expires_at)");
    }
}
