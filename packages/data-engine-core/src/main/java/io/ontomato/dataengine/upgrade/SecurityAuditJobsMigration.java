package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class SecurityAuditJobsMigration implements DataEngineMigration {
    private final JdbcTemplate jdbc;

    public SecurityAuditJobsMigration(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Override public String id() { return "20261219-security-audit-jobs"; }

    @Override public void run() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS security_alert_outbox (
                    event_id varchar(64) PRIMARY KEY REFERENCES audit_log(id) ON DELETE CASCADE,
                    available_at timestamptz NOT NULL DEFAULT now(),
                    attempts integer NOT NULL DEFAULT 0,
                    lease_token uuid,
                    delivered_at timestamptz
                )
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS idx_security_alert_outbox_ready
                ON security_alert_outbox (available_at) WHERE delivered_at IS NULL
                """);
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS security_audit_daily_report (
                    report_date date PRIMARY KEY, event_counts text NOT NULL, generated_at timestamptz NOT NULL DEFAULT now()
                )
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS idx_audit_security_report_time
                ON audit_log (operate_time) WHERE bussiness = 'SECURITY'
                """);
    }
}
