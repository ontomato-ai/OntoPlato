package io.ontomato.dataengine.migration;

import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@DependsOn("applicationCatalogUpgrade")
public record BuiltinApplicationOwnerMigration(JdbcTemplate jdbc) implements DataEngineMigration {
    @Override public String id() { return "20261211-builtin-application-owner"; }

    @Override public void run() {
        jdbc.update("""
            UPDATE sys_application SET owner_service = 'data-engine'
            WHERE owner_service = 'workbench' AND domain_id IS NULL AND kind = 'native'
              AND id IN ('application-gallery', 'home', 'agents', 'dashboards',
                         'schedules', 'operations', 'app-builder')
            """);
    }
}
