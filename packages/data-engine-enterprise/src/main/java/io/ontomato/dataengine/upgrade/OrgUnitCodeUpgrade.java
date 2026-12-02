package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.migration.DataEngineMigration;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Assign a code once to existing units, then enforce the same domain identity as for newly created units. */
@Component
@DependsOn("jdbcInitDb")
@RequiredArgsConstructor
public class OrgUnitCodeUpgrade implements DataEngineMigration {
    private final JdbcTemplate jdbc;

    @Override public String id() { return "20261111-org-unit-code"; }

    @Override public void run() {
        jdbc.execute("ALTER TABLE sys_org_unit ADD COLUMN IF NOT EXISTS code VARCHAR(255)");
        var missing = jdbc.queryForList("SELECT id FROM sys_org_unit WHERE code IS NULL OR trim(code)=''", String.class);
        jdbc.batchUpdate("UPDATE sys_org_unit SET code=? WHERE id=?", missing.stream()
                .map(id -> new Object[]{SysOrgUnit.newCode(), id}).toList());
        jdbc.execute("ALTER TABLE sys_org_unit ALTER COLUMN code SET NOT NULL");
        jdbc.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_sys_org_unit_domain_code ON sys_org_unit(domain_id, code)");
    }
}
