package io.ontomato.dataengine.upgrade;

import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.migration.DataEngineMigration;
import lombok.RequiredArgsConstructor;

/**
 * Moves the single external Key each membership used to hold (4.1.x and early 5.0 kept its hash in
 * {@code sys_domain_membership.api_key_hash}) into {@code sys_api_key}, where a member can hold several, then drops the
 * old column so nothing reads or revives it. The moved Key keeps working unchanged; it takes the membership's ID and
 * the neutral name "API Key". The 4.1.9 offline upgrade checks schedule credentials before the first 5.0 start, on the
 * old column, so it runs before this.
 */
@Component
@DependsOn("jdbcInitDb")
@RequiredArgsConstructor
public class ApiKeyTableMigration implements DataEngineMigration {
    private final JdbcTemplate jdbc;

    @Override public String id() { return "20261209-sys-api-key"; }

    @Override public void run() {
        jdbc.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_sys_api_key_hash ON sys_api_key (key_hash)");
        jdbc.execute("CREATE INDEX IF NOT EXISTS idx_sys_api_key_member ON sys_api_key (domain_id, user_id)");
        Boolean legacy = jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema() AND table_name = 'sys_domain_membership'
                    AND column_name = 'api_key_hash')
                """, Boolean.class);
        if (!legacy) return;
        jdbc.update("""
                INSERT INTO sys_api_key (id, user_id, domain_id, name, key_hash, create_time)
                SELECT id, user_id, domain_id, 'API Key', api_key_hash, COALESCE(modify_time, create_time, now())
                FROM sys_domain_membership WHERE api_key_hash <> ''
                """);
        jdbc.execute("ALTER TABLE sys_domain_membership DROP COLUMN api_key_hash");
    }
}
