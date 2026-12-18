package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

class JdbcAuthorizationStoreTest {
    private final ObjectTarget agent = new ObjectTarget("domain", Kind.AGENT, "agent");
    private JdbcAuthorizationStore store;
    private JdbcTemplate jdbc;
    private TransactionTemplate transactions;

    @BeforeEach
    void setUp() {
        var dataSource = new DriverManagerDataSource("jdbc:h2:mem:" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", "");
        jdbc = new JdbcTemplate(dataSource);
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        jdbc.execute("CREATE TABLE sys_post (id text PRIMARY KEY, domain_id text, post_type int, post_name text)");
        jdbc.execute("CREATE TABLE sys_role (id text PRIMARY KEY, domain_id text, role_type int)");
        jdbc.execute("CREATE TABLE sys_role_post_rlt (role_id text, post_id text, post_type int)");
        jdbc.execute("""
                CREATE TABLE object_policy_grant (
                    domain_id text, policy_id text, target_kind text, target_key text, verb text, scope jsonb,
                    PRIMARY KEY (domain_id, policy_id, target_kind, target_key, verb, scope))
                """);
        jdbc.update("""
                INSERT INTO sys_post VALUES ('default', 'domain', ?, 'Members'), ('editors', 'domain', ?, 'Editors'),
                    ('foreign', 'another-domain', ?, 'Foreign'), ('management', 'domain', ?, 'Management'),
                    ('data', 'domain', ?, 'Business data')
                """, PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.MANAGEMENT, PolicyTypes.BUSINESS_DATA);
        jdbc.update("INSERT INTO sys_role VALUES ('member', 'domain', ?), ('reviewers', 'domain', 0)", DomainMemberPolicy.ROLE_TYPE);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('member', 'default', ?)", PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('reviewers', 'editors', ?), ('reviewers', 'management', ?), "
                + "('reviewers', 'data', ?), ('reviewers', 'foreign', ?)",
                PolicyTypes.OBJECT, PolicyTypes.MANAGEMENT, PolicyTypes.BUSINESS_DATA, PolicyTypes.OBJECT);
        store = new JdbcAuthorizationStore(jdbc, new DomainMemberPolicy(jdbc));
    }

    @Test
    void domainAndSubjectPolicyReadsUseTheSameManagementAndObjectTypes() {
        var expected = Set.of(
                new PolicyRef("member", "default", PolicyKind.OBJECT),
                new PolicyRef("reviewers", "editors", PolicyKind.OBJECT),
                new PolicyRef("reviewers", "management", PolicyKind.MANAGEMENT));
        assertEquals(expected, Set.copyOf(store.domainRolePolicies("domain")));
        assertEquals(expected, Set.copyOf(store.policies("domain", Set.of("member", "reviewers"))));
        assertEquals(new PolicyRef("member", "default", PolicyKind.OBJECT), store.domainPolicy("domain"));
        assertThrows(ResponseStatusException.class, () -> store.grantObject(new ObjectGrant("data", agent, Verb.USE, null)));
        store.grantObject(new ObjectGrant("editors", agent, Verb.USE, null));
        assertEquals(List.of(new ObjectGrant("editors", agent, Verb.USE, null)), store.domainObjectGrants("domain"));

        var bare = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ENTRY, "app"), Verb.ENTER, null);
        var entry = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ENTRY, "app/main"), Verb.ENTER, null);
        var otherApp = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ENTRY, "app-extra/main"), Verb.ENTER, null);
        var defaultPolicy = new ObjectGrant("default", entry.target(), Verb.ENTER, null);
        var foreign = new ObjectGrant("foreign", new ObjectTarget("another-domain", Kind.ENTRY, "app/main"), Verb.ENTER, null);
        for (var grant : List.of(otherApp, entry, bare, defaultPolicy, foreign)) store.grantObject(grant);
        assertEquals(List.of(bare, otherApp, entry), store.policyEntryGrants("domain", "editors"));
        assertEquals(List.of(defaultPolicy, bare, entry), store.applicationEntryGrants("domain", "app"));
        assertEquals(List.of(foreign), store.applicationEntryGrants("another-domain", "app"));

        var action = new ObjectTarget("domain", Kind.ACTION, "act");
        var view = new ObjectGrant("editors", action, Verb.VIEW, null);
        var edit = new ObjectGrant("editors", action, Verb.EDIT, null);
        var other = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ACTION, "act-more"), Verb.VIEW, null);
        var foreignAction = new ObjectGrant("foreign", new ObjectTarget("another-domain", Kind.ACTION, "act"), Verb.VIEW, null);
        var otherKind = new ObjectGrant("editors", new ObjectTarget("domain", Kind.AGENT, "act"), Verb.USE, null);
        for (var grant : List.of(view, edit, other, foreignAction, otherKind)) store.grantObject(grant);
        assertEquals(List.of(edit, view, other), store.policyActionGrants("domain", "editors"));
        assertEquals(List.of(edit, view), store.actionPolicyGrants("domain", "act"));
        assertEquals(List.of(foreignAction), store.actionPolicyGrants("another-domain", "act"));

        var readFn = new ObjectGrant("editors", new ObjectTarget("domain", Kind.READ_FUNCTION, "fn"), Verb.USE, null);
        var writeFn = new ObjectGrant("editors", new ObjectTarget("domain", Kind.WRITE_FUNCTION, "fn"), Verb.EDIT, null);
        var otherFn = new ObjectGrant("editors", new ObjectTarget("domain", Kind.READ_FUNCTION, "fn-other"), Verb.VIEW, null);
        var otherPolicy = new ObjectGrant("default", readFn.target(), Verb.USE, null);
        var foreignFn = new ObjectGrant("foreign", new ObjectTarget("another-domain", Kind.READ_FUNCTION, "fn"), Verb.VIEW, null);
        var otherPanel = new ObjectGrant("default", new ObjectTarget("domain", Kind.PANEL, "panel-other"), Verb.USE, null);
        var panel = new ObjectGrant("default", new ObjectTarget("domain", Kind.PANEL, "panel"), Verb.USE, null);
        for (var grant : List.of(writeFn, readFn, otherFn, otherPolicy, foreignFn, panel, otherPanel)) store.grantObject(grant);
        var functionKinds = Set.of(Kind.READ_FUNCTION, Kind.WRITE_FUNCTION);
        assertEquals(List.of(readFn, otherFn, writeFn), store.policyObjectGrants("domain", "editors", functionKinds));
        assertEquals(List.of(otherPolicy, readFn, writeFn), store.targetObjectGrants("domain", "fn", functionKinds));
        assertEquals(Set.of("panel"), store.policyUseKeys("domain", "default", Kind.PANEL, Set.of("panel", "missing")));
    }

    @Test
    void replacesLevelsInOnePolicyWithSingleExplicitVerbRowAndKeepsOtherPolicies() {
        var use = new ObjectGrant("default", agent, Verb.USE, null);
        store.grantObject(use);
        replace("editors", Verb.EDIT);
        assertEquals(List.of(new ObjectGrant("editors", agent, Verb.EDIT, null)),
                store.objectGrants(agent, Verb.EDIT, Set.of("editors")));
        assertTrue(store.objectGrants(agent, Verb.USE, Set.of("editors")).isEmpty());
        assertEquals(List.of(new ObjectGrant("editors", agent, Verb.EDIT, null)),
                store.objectGrantsForVerbs(agent, Set.of(Verb.USE, Verb.VIEW, Verb.EDIT), Set.of("editors")));
        assertEquals(List.of(
                new NamedObjectGrant("editors", "Editors", agent, Verb.EDIT, null),
                new NamedObjectGrant("default", DomainMemberPolicy.displayName(true, null), agent, Verb.USE, null)),
                store.namedObjectGrants(agent));

        replace("editors", Verb.VIEW);
        assertTrue(store.objectGrants(agent, Verb.EDIT, Set.of("editors")).isEmpty());
        assertEquals(List.of(new ObjectGrant("editors", agent, Verb.VIEW, null)),
                store.objectGrants(agent, Verb.VIEW, Set.of("editors")));

        replace("editors", null);
        assertEquals(List.of(new NamedObjectGrant("default", DomainMemberPolicy.displayName(true, null), agent, Verb.USE, null)),
                store.namedObjectGrants(agent));
    }

    @Test
    void defaultPolicyAllowsUseAndRevocationButRejectsHigherLevels() {
        var policyId = store.domainPolicy("domain").policyId();
        var use = new ObjectGrant(policyId, agent, Verb.USE, null);
        store.grantObject(use);
        assertThrows(ResponseStatusException.class, () -> replace(policyId, Verb.VIEW));
        assertThrows(ResponseStatusException.class, () -> store.grantObject(new ObjectGrant(policyId, agent, Verb.EDIT, null)));
        assertThrows(ResponseStatusException.class, () -> replace("foreign", Verb.EDIT));
        assertThrows(ResponseStatusException.class, () -> replace("management", Verb.EDIT));
        assertEquals(List.of(new NamedObjectGrant(policyId, DomainMemberPolicy.displayName(true, null), agent, Verb.USE, null)),
                store.namedObjectGrants(agent));
        store.revokeObject(use);
        assertTrue(store.namedObjectGrants(agent).isEmpty());
    }

    @Test
    void aSharedCanonicalPolicyAndAnExclusiveCustomPolicyAreNotDefaultMigrationTargets() {
        String name = DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME;
        jdbc.update("INSERT INTO sys_role VALUES ('admin', 'domain', 1)");
        jdbc.update("INSERT INTO sys_post VALUES ('canonical', 'domain', ?, ?), ('custom', 'domain', ?, 'Customized')",
                PolicyTypes.OBJECT, name, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('admin', 'canonical', ?), ('reviewers', 'canonical', ?), ('admin', 'custom', ?)",
                PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.OBJECT);
        assertNull(DomainDefaultPolicies.findExclusiveDefault(jdbc, "domain", "admin", name, PolicyTypes.OBJECT));

        jdbc.update("DELETE FROM sys_role_post_rlt WHERE role_id = 'reviewers' AND post_id = 'canonical'");
        assertEquals("canonical", DomainDefaultPolicies.findExclusiveDefault(jdbc, "domain", "admin", name, PolicyTypes.OBJECT));
    }

    @Test
    void effectiveFunctionGrantsExcludeMissingTargetsAndDirectionMismatchesWhileRawRowsRemainEditable() {
        jdbc.execute("CREATE TABLE function (id text, domain_id text, operation text)");
        jdbc.update("INSERT INTO function VALUES ('reader', 'domain', ?), ('writer', 'domain', ?)",
                AuthorizationPolicies.functionOperation(Kind.READ_FUNCTION), AuthorizationPolicies.functionOperation(Kind.WRITE_FUNCTION));
        var read = new ObjectGrant("editors", new ObjectTarget("domain", Kind.READ_FUNCTION, "reader"), Verb.USE, null);
        var wrongKind = new ObjectGrant("editors", new ObjectTarget("domain", Kind.WRITE_FUNCTION, "reader"), Verb.EDIT, null);
        var missing = new ObjectGrant("editors", new ObjectTarget("domain", Kind.WRITE_FUNCTION, "absent"), Verb.EDIT, null);
        for (var grant : List.of(read, wrongKind, missing)) store.grantObject(grant);

        assertEquals(Set.of(read, wrongKind, missing), Set.copyOf(store.policyObjectGrants("domain", "editors")));
        assertEquals(List.of(read), store.effectivePolicyObjectGrants("domain", "editors"));
    }

    @Test
    void preciseRetirementAndApplicationRetirementKeepUnrelatedWildcardRows() {
        var all = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ENTRY, "*"), Verb.ENTER, null);
        var app = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ENTRY, "app/*"), Verb.ENTER, null);
        var another = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ENTRY, "app-other/*"), Verb.ENTER, null);
        var entry = new ObjectGrant("editors", new ObjectTarget("domain", Kind.ENTRY, "app/page"), Verb.ENTER, null);
        var kind = new ObjectGrant("editors", new ObjectTarget("domain", Kind.AGENT, "*"), Verb.USE, null);
        for (var grant : List.of(all, app, another, entry, kind)) store.grantObject(grant);

        store.retireEntries("domain", Set.of(entry.target().id()));
        store.retireObject(agent);
        assertEquals(Set.of(all, app, another, kind), Set.copyOf(store.policyObjectGrants("domain", "editors")));
        assertEquals(Set.of(all, app), Set.copyOf(store.objectGrants(
                new ObjectTarget("domain", Kind.ENTRY, "app/future"), Verb.ENTER, Set.of("editors"))));

        store.retireApplicationEntries("domain", "app");
        assertEquals(Set.of(all, another, kind), Set.copyOf(store.policyObjectGrants("domain", "editors")));
    }

    @Test
    void objectPolicyCandidatesReturnsOnlyNonReservedObjectPoliciesSortedByName() {
        var jdbc = new JdbcTemplate(new DriverManagerDataSource("jdbc:h2:mem:" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", ""));
        jdbc.execute("CREATE TABLE sys_post (id text PRIMARY KEY, domain_id text, post_type int, post_name text)");
        jdbc.execute("CREATE TABLE sys_role (id text PRIMARY KEY, domain_id text, role_type int)");
        jdbc.execute("CREATE TABLE sys_role_post_rlt (role_id text, post_id text, post_type int)");
        jdbc.update("""
                INSERT INTO sys_post VALUES
                    ('default', 'domain', ?, 'Domain Default'),
                    ('beta', 'domain', ?, 'Beta Policy'),
                    ('alpha', 'domain', ?, 'alpha Policy'),
                    ('mgmt', 'domain', ?, 'Management'),
                    ('data', 'domain', ?, 'Business Data'),
                    ('other-domain', 'other', ?, 'Other Domain Object')
                """, PolicyTypes.OBJECT, PolicyTypes.OBJECT, PolicyTypes.OBJECT,
                PolicyTypes.MANAGEMENT, PolicyTypes.BUSINESS_DATA, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role VALUES ('member', 'domain', ?), ('custom', 'domain', 0)", DomainMemberPolicy.ROLE_TYPE);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES ('member', 'default', ?), ('custom', 'beta', ?)",
                PolicyTypes.OBJECT, PolicyTypes.OBJECT);

        var candidateStore = new JdbcAuthorizationStore(jdbc, new DomainMemberPolicy(jdbc));
        assertEquals(List.of(
                new AuthorizationPolicies.ObjectPolicyCandidate("alpha", "alpha Policy"),
                new AuthorizationPolicies.ObjectPolicyCandidate("beta", "Beta Policy")),
                candidateStore.objectPolicyCandidates("domain"));
        assertEquals(List.of(), candidateStore.objectPolicyCandidates("empty-domain"));
    }

    private void replace(String policy, Verb level) {
        transactions.executeWithoutResult(ignored -> store.replaceObjectLevel(policy, agent, level));
    }
}
