package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class LoginProtectionMigration implements DataEngineMigration {
    private final JdbcTemplate jdbc;

    public LoginProtectionMigration(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public String id() {
        return "20261217-login-protection";
    }

    @Override
    public void run() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_login_throttle (
                    kind varchar(16) NOT NULL,
                    subject varchar(64) NOT NULL,
                    attempts integer NOT NULL,
                    window_end timestamp with time zone NOT NULL,
                    locked_until timestamp with time zone,
                    PRIMARY KEY (kind, subject)
                )
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS idx_sys_login_throttle_window
                ON sys_login_throttle (window_end)
                """);
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_consumed_login_challenge (
                    id uuid PRIMARY KEY,
                    expires_at timestamp with time zone NOT NULL
                )
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS idx_sys_consumed_login_challenge_expiry
                ON sys_consumed_login_challenge (expires_at)
                """);
    }
}
