package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.migration.DataEngineMigration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Ensures the group-level management policy table exists on existing databases without dropping legacy tables. */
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
