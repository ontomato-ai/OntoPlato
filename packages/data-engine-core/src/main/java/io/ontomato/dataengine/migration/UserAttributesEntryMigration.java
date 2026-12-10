package io.ontomato.dataengine.migration;

import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import org.springframework.stereotype.Component;

/**
 * The User attributes entry, added after domains existed, reaches the policies that already admit Members in both
 * applications that list it. Domains created later get it from the default grants.
 */
@Component
public record UserAttributesEntryMigration(ApplicationEntryPolicies entries) implements DataEngineMigration {
    @Override public String id() { return "20261211-grant-user-attributes-entry"; }

    @Override public void run() {
        entries.grantAlongside("permissions/permissions-members", "permissions/permissions-user-attributes");
        entries.grantAlongside("ontology/ontology-members", "ontology/ontology-user-attributes");
    }
}
