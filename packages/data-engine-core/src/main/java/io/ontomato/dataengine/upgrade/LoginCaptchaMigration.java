package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class LoginCaptchaMigration implements DataEngineMigration {
    private final JdbcTemplate jdbc;

    public LoginCaptchaMigration(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override public String id() { return "20261219-login-captcha"; }

    @Override public void run() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_login_captcha (
                    id uuid PRIMARY KEY, subject varchar(64) NOT NULL,
                    answer_digest varchar(64) NOT NULL, expires_at timestamptz NOT NULL
                )
                """);
        jdbc.execute("CREATE INDEX IF NOT EXISTS idx_sys_login_captcha_expiry ON sys_login_captcha(expires_at)");
    }
}
