package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.ontomato.dataengine.migration.DataEngineMigration;
import io.ontomato.dataengine.migration.DataEngineMigrationRunner;
import io.ontomato.dataengine.migration.UserAttributesEntryMigration;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.boot.DefaultApplicationArguments;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/** The User attributes entry reaches existing domains once, where Members is already admitted. */
class UserAttributesEntryMigrationTest {
    private static final String MEMBERS = "permissions/permissions-members";
    private static final String ATTRIBUTES = "permissions/permissions-user-attributes";
    private static final String ONTOLOGY_MEMBERS = "ontology/ontology-members";
    private static final String ONTOLOGY_ATTRIBUTES = "ontology/ontology-user-attributes";

    @Test
    void policiesAdmittingMembersGetUserAttributesOnceAndARevocationStands() {
        try (var database = new PostgresTestDatabase()) {
            var jdbc = database.open();
            jdbc.execute("""
                CREATE TABLE sys_domain(id varchar(64) PRIMARY KEY);
                CREATE TABLE sys_post(id varchar(64) PRIMARY KEY, domain_id varchar(64), post_type integer);
                CREATE TABLE sys_role(id varchar(64), domain_id varchar(64), role_type integer);
                CREATE TABLE sys_role_post_rlt(role_id varchar(64), post_id varchar(64), post_type integer);
                """);
            new AuthorizationSchemaUpgrade(jdbc, null, null, null).run();
            jdbc.update("INSERT INTO sys_domain VALUES ('a'), ('b')");
            jdbc.update("""
                    INSERT INTO sys_post VALUES ('a-admin', 'a', ?), ('a-other', 'a', ?), ('b-admin', 'b', ?),
                        ('b-business', 'b', ?)
                    """, PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.BUSINESS_DATA);
            jdbc.update("""
                    INSERT INTO object_policy_grant VALUES
                      ('a', 'a-admin', 'ENTRY', ?, 'ENTER', 'null'),
                      ('a', 'a-admin', 'ENTRY', ?, 'ENTER', 'null'),
                      ('a', 'a-other', 'ENTRY', 'permissions/permissions-roles', 'ENTER', 'null'),
                      ('b', 'b-admin', 'ENTRY', ?, 'ENTER', 'null'),
                      ('b', 'b-business', 'ENTRY', ?, 'ENTER', 'null')
                    """, MEMBERS, ONTOLOGY_MEMBERS, MEMBERS, MEMBERS);
            var store = new JdbcAuthorizationStore(jdbc, new DomainMemberPolicy(jdbc));
            var runner = runner(jdbc, database, new UserAttributesEntryMigration(new ApplicationEntryPolicies(null, store, null, null)));

            runner.run(new DefaultApplicationArguments());
            assertEquals(Set.of(MEMBERS, ONTOLOGY_MEMBERS, ATTRIBUTES, ONTOLOGY_ATTRIBUTES), entries(jdbc, "a-admin"));
            assertEquals(Set.of("permissions/permissions-roles"), entries(jdbc, "a-other"));
            assertEquals(Set.of(MEMBERS, ATTRIBUTES), entries(jdbc, "b-admin"));
            // Only object policies admit entries.
            assertEquals(Set.of(MEMBERS), entries(jdbc, "b-business"));

            // An administrator revokes it; the next start does not grant it again.
            jdbc.update("DELETE FROM object_policy_grant WHERE policy_id = 'b-admin' AND target_key = ?", ATTRIBUTES);
            runner.run(new DefaultApplicationArguments());
            assertEquals(Set.of(MEMBERS), entries(jdbc, "b-admin"));
        }
    }

    @Test
    void aNewDomainGetsTheEntryFromTheDefaultGrants() {
        assertTrue(DomainDefaultObjectGrants.administratorRoleEntries().containsAll(Set.of(ATTRIBUTES, ONTOLOGY_ATTRIBUTES)));
    }

    private static DataEngineMigrationRunner runner(JdbcTemplate jdbc, PostgresTestDatabase database, DataEngineMigration migration) {
        var runner = new DataEngineMigrationRunner();
        ReflectionTestUtils.setField(runner, "jdbcTemplate", jdbc);
        ReflectionTestUtils.setField(runner, "transactions", new TransactionTemplate(new DataSourceTransactionManager(database.dataSource())));
        ReflectionTestUtils.setField(runner, "migrations", List.of(migration));
        return runner;
    }

    private static Set<String> entries(JdbcTemplate jdbc, String policyId) {
        return Set.copyOf(jdbc.queryForList("SELECT target_key FROM object_policy_grant WHERE policy_id = ? AND target_kind = 'ENTRY'",
                String.class, policyId));
    }
}
