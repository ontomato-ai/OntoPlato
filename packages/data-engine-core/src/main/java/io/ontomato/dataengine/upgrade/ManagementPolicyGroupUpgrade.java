package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Replaces per-operation management policy rows with group-level management grants on existing development databases. */
@Component
public record ManagementPolicyGroupUpgrade(JdbcTemplate jdbc) implements DataEngineMigration {
    @Override
    public String id() {
        return "20261210-management-policy-group";
    }

    @Override
    public void run() {
        AuthorizationSchemaUpgrade.ensureManagementPolicyGroupTable(jdbc);
    }
}
