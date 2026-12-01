package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static io.ontomato.dataengine.service.authorization.EntryDependencyChanges.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

class EntryDependencyPublicationTest {
    private record Fixture(JdbcTemplate jdbc, JdbcAuthorizationStore store, ApplicationCatalog catalog,
                           EntryDependencyChanges changes, TransactionTemplate transactions) {}

    private static Fixture fixture(PostgresTestDatabase database) {
        var jdbc = database.open();
        jdbc.execute("""
            CREATE TABLE sys_domain(id varchar(64) PRIMARY KEY);
            CREATE TABLE sys_post(id varchar(64) PRIMARY KEY, domain_id varchar(64), post_type integer);
            CREATE TABLE sys_role(id varchar(64), domain_id varchar(64), role_type integer);
            CREATE TABLE sys_role_post_rlt(role_id varchar(64), post_id varchar(64), post_type integer);
            """);
        new AuthorizationSchemaUpgrade(jdbc, null, null, null).run();
        jdbc.update("INSERT INTO sys_domain VALUES ('domain')");
        jdbc.update("INSERT INTO sys_post VALUES ('policy', 'domain', ?)", PolicyTypes.OBJECT);
        var transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));
        var store = new JdbcAuthorizationStore(jdbc, new DomainMemberPolicy(jdbc));
        var catalog = mock(ApplicationCatalog.class);
        var changes = new EntryDependencyChanges(store, catalog, transactions, jdbc);
        changes.run();
        return new Fixture(jdbc, store, catalog, changes, transactions);
    }

    @Test
    void catalogueKeysSharePointAdmissionAndExcludeNonObjectPolicies() {
        try (var database = new PostgresTestDatabase()) {
            var setup = fixture(database);
            var store = setup.store();
            var jdbc = setup.jdbc();
            jdbc.update("INSERT INTO sys_domain VALUES ('another')");
            jdbc.update("""
                    INSERT INTO sys_post VALUES ('second', 'domain', ?), ('unassigned', 'domain', ?),
                        ('business', 'domain', ?), ('management', 'domain', ?), ('foreign', 'another', ?)
                    """, PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.BUSINESS_DATA,
                    PolicyTypes.MANAGEMENT, PolicyTypes.OBJECT);
            jdbc.update("INSERT INTO sys_role VALUES ('reader', 'domain', 1)");
            jdbc.update("""
                    INSERT INTO sys_role_post_rlt VALUES ('reader', 'policy', ?), ('reader', 'second', ?),
                        ('reader', 'unassigned', ?), ('reader', 'business', ?), ('reader', 'management', ?)
                    """, PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.BUSINESS_DATA,
                    PolicyTypes.BUSINESS_DATA, PolicyTypes.MANAGEMENT);
            jdbc.update("""
                    INSERT INTO object_policy_grant VALUES
                      ('domain', 'policy', 'PROJECTION', 'use', 'USE', 'null'),
                      ('domain', 'second', 'PROJECTION', 'use', 'USE', 'null'),
                      ('domain', 'policy', 'PROJECTION', 'edit', 'EDIT', 'null'),
                      ('domain', 'policy', 'PANEL', 'wrong-kind', 'USE', 'null'),
                      ('domain', 'unassigned', 'PROJECTION', 'not-assigned', 'USE', 'null'),
                      ('domain', 'business', 'PROJECTION', 'business', 'USE', 'null'),
                      ('domain', 'management', 'PROJECTION', 'management', 'USE', 'null'),
                      ('another', 'foreign', 'PROJECTION', 'foreign', 'USE', 'null')
                    """);

            var policies = store.policies("domain", Set.of("reader")).stream()
                    .filter(policy -> policy.kind() == PolicyKind.OBJECT)
                    .map(PolicyRef::policyId).collect(Collectors.toSet());
            assertEquals(Set.of("policy", "second"), policies);
            var result = store.objectKeysByVerb("domain", Kind.PROJECTION, Set.of(Verb.USE, Verb.EDIT), policies);
            assertEquals(Map.of(Verb.USE, Set.of("use"), Verb.EDIT, Set.of("edit")), result);
            assertEquals(2, store.objectGrants(new ObjectTarget("domain", Kind.PROJECTION, "use"), Verb.USE, policies).size());
            assertTrue(store.objectGrants(new ObjectTarget("domain", Kind.PROJECTION, "edit"), Verb.USE, policies).isEmpty());
            assertTrue(store.objectGrants(new ObjectTarget("domain", Kind.PROJECTION, "business"), Verb.USE, policies).isEmpty());
            assertEquals(Set.of("use"), store.objectKeysByVerb("domain", Kind.PROJECTION, Set.of(Verb.USE),
                    Set.of("policy", "business", "management", "foreign")).get(Verb.USE));
            assertEquals(Map.of(), store.objectKeysByVerb("domain", Kind.PROJECTION, Set.of(Verb.USE), Set.of()));
        }
    }

    @Test
    void ignoredChangesCannotReplayAndWithdrawnEntriesCannotReceiveCandidates() {
        try (var database = new PostgresTestDatabase()) {
            var setup = fixture(database);
            var store = setup.store();

            var entry = new ObjectTarget("domain", Kind.ENTRY, "app/entry");
            var entryGrant = new ObjectGrant("policy", entry, Verb.ENTER, null);
            var panel = new ObjectTarget("domain", Kind.PANEL, "panel");
            var panelGrant = new ObjectGrant("policy", panel, Verb.USE, null);
            when(setup.catalog().ownsEntry("domain", entry.id())).thenReturn(true);
            store.grantObject(entryGrant);
            var publication = new Publication("domain", new Source("panel", "1", "actor"),
                    List.of(new EntryChange(entry.id(), List.of(), List.of(new Dependency(Kind.PANEL, panel.id(), Verb.USE, null)))));

            setup.changes().apply(publication);
            var proposals = store.pendingGrants("domain", "policy");
            assertEquals(1, proposals.size());
            store.resolvePendingGrant("domain", "policy", proposals.getFirst().id(), false, null);
            setup.changes().apply(publication);
            assertTrue(store.pendingGrants("domain", "policy").isEmpty());

            setup.transactions().executeWithoutResult(status -> store.revokeObject(entryGrant));
            store.addPendingGrant(new PendingGrant(0, "panel", "2", "actor", entry, panelGrant));
            assertTrue(store.pendingGrants("domain", "policy").isEmpty());
        }
    }

    @Test
    void changingAnEntryLiteralReplacesItsMetricCandidateAndKeepsTheSharedPanelCandidate() {
        try (var database = new PostgresTestDatabase()) {
            var setup = fixture(database);
            var store = setup.store();
            var entry = new ObjectTarget("domain", Kind.ENTRY, "app/entry");
            when(setup.catalog().ownsEntry("domain", entry.id())).thenReturn(true);
            store.grantObject(new ObjectGrant("policy", entry, Verb.ENTER, null));

            var panel = new Dependency(Kind.PANEL, "panel", Verb.USE, null);
            var oldMetric = new Dependency(Kind.METRIC, "old-metric", Verb.USE, null);
            var newMetric = new Dependency(Kind.METRIC, "new-metric", Verb.USE, null);
            var before = List.of(panel, oldMetric);
            setup.changes().apply(new Publication("domain", new Source("application", "1", "actor"),
                    List.of(new EntryChange(entry.id(), List.of(), before))));

            var candidates = store.pendingGrants("domain", "policy");
            assertEquals(Set.of(
                    new ObjectTarget("domain", Kind.PANEL, panel.objectKey()),
                    new ObjectTarget("domain", Kind.METRIC, oldMetric.objectKey())),
                    candidates.stream().map(pending -> pending.grant().target()).collect(Collectors.toSet()));
            var sharedPanel = candidates.stream()
                    .filter(pending -> pending.grant().target().kind() == Kind.PANEL).findFirst().orElseThrow();

            setup.changes().apply(new Publication("domain", new Source("application", "2", "actor"),
                    List.of(new EntryChange(entry.id(), before, List.of(panel, newMetric)))));

            var updated = store.pendingGrants("domain", "policy");
            assertEquals(2, updated.size());
            assertTrue(updated.contains(sharedPanel));
            var replacement = updated.stream().filter(pending -> pending.grant().target().kind() == Kind.METRIC)
                    .findFirst().orElseThrow();
            assertEquals(new ObjectGrant("policy", new ObjectTarget("domain", Kind.METRIC, newMetric.objectKey()),
                    Verb.USE, null), replacement.grant());
            assertEquals(entry, replacement.entry());
            assertEquals("2", replacement.changeKey());
        }
    }
}
