package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import java.util.Map;
import org.springframework.test.util.ReflectionTestUtils;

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
    private GovernedProductStorageService products;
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
        products = mock(GovernedProductStorageService.class);
        ReflectionTestUtils.setField(store, "products", products);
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
        when(products.publishedAuthorizationFacts("domain", ProductStorageTypes.Kind.PANEL))
                .thenReturn(Map.of("panel", new OwnerFacts(null, DefinitionState.PUBLISHED)));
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
    void migrationLeavesCustomizedPoliciesWithCanonicalNamesAndCreatesCleanAdministratorDefaults() {
        jdbc.execute("ALTER TABLE sys_post ADD full_data int DEFAULT 0");
        jdbc.execute("CREATE TABLE sys_data_permission (post_id text, class_name text)");
        jdbc.execute("""
                CREATE TABLE management_policy_operation (
                    domain_id text, policy_id text, operation_id text,
                    PRIMARY KEY (domain_id, policy_id, operation_id))
                """);
        jdbc.execute("CREATE TABLE sys_domain (id text PRIMARY KEY)");
        jdbc.update("INSERT INTO sys_domain VALUES ('domain')");
        jdbc.update("INSERT INTO sys_role VALUES ('superAdmin', NULL, 1), ('old-admin', 'deleted-domain', 1)");
        jdbc.update("INSERT INTO sys_role VALUES ('admin', 'domain', 1)");
        jdbc.update("""
                INSERT INTO sys_post (id, domain_id, post_type, post_name) VALUES
                    ('custom-data', 'domain', ?, ?), ('custom-management', 'domain', ?, ?), ('custom-object', 'domain', ?, ?)
                """, PolicyTypes.BUSINESS_DATA, DomainDefaultPolicies.ADMIN_DATA_POLICY_NAME,
                PolicyTypes.MANAGEMENT, DomainDefaultPolicies.ADMIN_MANAGEMENT_POLICY_NAME,
                PolicyTypes.OBJECT, DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME);
        jdbc.update("""
                INSERT INTO sys_role_post_rlt VALUES
                    ('admin', 'custom-data', ?), ('admin', 'custom-management', ?), ('admin', 'custom-object', ?)
                """, PolicyTypes.BUSINESS_DATA, PolicyTypes.MANAGEMENT, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_data_permission VALUES ('custom-data', 'Customer')");
        store.grantManagementOperation("domain", "custom-management", AuthorizationPolicies.READ);
        var exact = new ObjectGrant("custom-object", agent, Verb.USE, null);
        store.grantObject(exact);

        var posts = mock(io.ontomato.dataengine.service.sys.PostSvc.class);
        when(posts.createPresetPolicy(any())).thenAnswer(call -> {
            io.ontomato.dataengine.dao.sys.SysPost post = call.getArgument(0);
            String id = "default-" + post.getPostType();
            jdbc.update("INSERT INTO sys_post VALUES (?, ?, ?, ?, ?)", id, post.getDomainId(), post.getPostType(),
                    post.getPostName() + " 2", post.getFullData());
            return id;
        });
        var links = mock(io.ontomato.dataengine.dao.sys.SysRolePostRltDao.class);
        when(links.insert(any())).thenAnswer(call -> {
            io.ontomato.dataengine.dao.sys.SysRolePostRlt link = call.getArgument(0);
            jdbc.update("INSERT INTO sys_role_post_rlt VALUES (?, ?, ?)", link.getRoleId(), link.getPostId(), link.getPostType());
            return link.getPostId();
        });

        var authorizationPolicies = new AuthorizationPolicies(store,
                new ManagementOperations(List.of(new AuthorizationPolicies.Operations())), null, null, null);
        new AdminDefaultWildcardGrantsMigration(jdbc, posts, links, store, authorizationPolicies).run();

        assertEquals(0, jdbc.queryForObject(
                "SELECT count(*) FROM sys_role_post_rlt WHERE role_id IN ('superAdmin', 'old-admin')", Integer.class));
        assertEquals(List.of(exact), store.policyObjectGrants("domain", "custom-object"));
        assertEquals(Set.of(AuthorizationPolicies.READ), store.managementOperations("domain", Set.of("custom-management")));
        assertEquals(0, jdbc.queryForObject("SELECT full_data FROM sys_post WHERE id = 'custom-data'", Integer.class));
        assertEquals(1, jdbc.queryForObject("SELECT full_data FROM sys_post WHERE id = ?", Integer.class,
                "default-" + PolicyTypes.BUSINESS_DATA));
        assertEquals(List.of("custom-data"), jdbc.queryForList("SELECT post_id FROM sys_data_permission", String.class));
        assertEquals(Set.of("*"), store.managementOperations("domain", Set.of("default-" + PolicyTypes.MANAGEMENT)));
        assertEquals(Set.of("admin"), store.policyRoleIds("domain", "default-" + PolicyTypes.OBJECT));
        assertTrue(store.policyObjectGrants("domain", "default-" + PolicyTypes.OBJECT, Set.of(Kind.AGENT)).stream()
                .anyMatch(grant -> grant.target().kind() == Kind.AGENT && grant.target().id().equals("*") && grant.verb() == Verb.EDIT));
    }

    @Test
    void sameDomainManagementRestorePreservesWildcardAndExplicitRows() {
        jdbc.execute("""
                CREATE TABLE management_policy_operation (
                    domain_id text, policy_id text, operation_id text,
                    PRIMARY KEY (domain_id, policy_id, operation_id))
                """);
        String removed = AuthorizationPolicies.READ;
        String retained = AuthorizationPolicies.CHANGE;
        for (String id : List.of("*", removed, retained)) store.grantManagementOperation("domain", "management", id);
        var backup = store.managementOperations("domain", Set.of("management"));
        var authorization = mock(AuthorizationService.class);
        var policies = new AuthorizationPolicies(store, new ManagementOperations(List.of(new AuthorizationPolicies.Operations())),
                authorization, null, null);
        policies.restoreManagementOperations("domain", "management", List.of());
        policies.restoreManagementOperations("domain", "management", List.copyOf(backup));
        assertEquals(Set.of("*", removed, retained), store.managementOperations("domain", Set.of("management")));

        var subject = mock(AuthorizationService.SubjectContext.class);
        when(subject.identity()).thenReturn(new AuthorizationService.VerifiedIdentity(
                "domain", "admin", AuthorizationService.CredentialLimit.UNRESTRICTED));
        when(authorization.decide(eq(subject), any())).thenReturn(AuthorizationService.Decision.ALLOWED);
        policies.replaceManagementOperations(subject, "management", List.of("*", retained, retained));
        assertEquals(Set.of("*", retained), store.managementOperations("domain", Set.of("management")));
    }

    @Test
    void executeWildcardProjectsOnlyPublishedActionsIntoRowsAndSharedIds() {
        jdbc.execute("CREATE TABLE action (id text, domain_id text, status text, created_by text, coauthor_ids text)");
        for (String status : List.of("PUBLISHED", "UNUSED", "PENDING_REVIEW")) {
            jdbc.update("INSERT INTO action VALUES (?, 'domain', ?, 'owner', '[]')", status, status);
        }
        jdbc.update("""
                INSERT INTO object_policy_grant VALUES ('domain', 'default', 'ACTION', '*', 'EXECUTE', '{"kind":"all"}' FORMAT JSON)
                """);
        var wildcard = new ObjectGrant("default", new ObjectTarget("domain", Kind.ACTION, "*"), Verb.EXECUTE,
                io.ontomato.dataengine.bean.workflow.GrantScope.ALL);
        var rows = store.expandObjectGrants("domain", "owner", List.of(wildcard));
        assertEquals(List.of("PUBLISHED"), rows.stream().map(row -> row.target().id()).toList());
        assertEquals(Set.of("PUBLISHED"), store.policyUseKeys("domain", "default", Kind.ACTION, null));
        assertTrue(store.policyUseKeys("domain", "default", Kind.ACTION, Set.of("UNUSED")).isEmpty());

        var edit = new ObjectGrant("editors", wildcard.target(), Verb.EDIT, null);
        assertTrue(store.expandObjectGrants("domain", "owner", List.of(edit)).stream()
                .anyMatch(row -> row.target().id().equals("UNUSED") && row.verb() == Verb.EDIT));
    }

    @Test
    void wildcardSharingExpandsLiveAndBuiltinIdsAndUsesTheSameFilteredDirectory() {
        var wildcard = new ObjectGrant("default", new ObjectTarget("domain", Kind.PANEL, "*"), Verb.USE, null);
        store.grantObject(wildcard);
        var published = new OwnerFacts(null, DefinitionState.PUBLISHED);
        when(products.publishedAuthorizationFacts("domain", ProductStorageTypes.Kind.PANEL)).thenReturn(Map.of(
                "panel-new", published, "builtin-product-frame", published,
                "draft", new OwnerFacts("owner", DefinitionState.DRAFT)));
        var all = store.policyUseKeys("domain", "default", Kind.PANEL, null);
        assertEquals(Set.of("panel-new", "builtin-product-frame"), all);
        assertEquals(Set.of("builtin-product-frame"), store.policyUseKeys("domain", "default", Kind.PANEL,
                Set.of("builtin-product-frame", "draft", "*", "deleted")));
    }

    @Test
    void storedFunctionAndMetricFactsFollowThePersistedDirectionDomainAndStatus() {
        jdbc.execute("""
                CREATE TABLE function (id text, domain_id text, operation text,
                    published boolean, created_by text, coauthor_ids text, scope text DEFAULT 'domain')
                """);
        jdbc.update("""
                INSERT INTO function(id, domain_id, operation, published, created_by, coauthor_ids) VALUES ('reader', 'domain', 'OPERATION_READ', true, 'author', '["collaborator"]')
                """);
        jdbc.update("INSERT INTO function(id, domain_id, operation, published, created_by, coauthor_ids) VALUES ('writer', 'domain', 'OPERATION_WRITE', false, 'author', '[]')");
        var read = new ObjectTarget("domain", Kind.READ_FUNCTION, "reader");
        var write = new ObjectTarget("domain", Kind.WRITE_FUNCTION, "writer");
        assertTrue(store.registeredTarget(read));
        assertTrue(store.registeredTarget(write));
        assertEquals(new OwnerFacts("author", DefinitionState.PUBLISHED, List.of("collaborator")), store.storedOwnerFacts(read));
        assertEquals(new OwnerFacts("author", DefinitionState.DRAFT), store.storedOwnerFacts(write));
        for (var mismatched : List.of(new ObjectTarget("domain", Kind.WRITE_FUNCTION, "reader"),
                new ObjectTarget("domain", Kind.READ_FUNCTION, "writer"),
                new ObjectTarget("another-domain", Kind.READ_FUNCTION, "reader"))) {
            assertFalse(store.registeredTarget(mismatched));
            assertNull(store.storedOwnerFacts(mismatched));
        }

        jdbc.execute("CREATE TABLE metric_view (id text, domain_id text, status text, created_by text, coauthor_ids text, scope text DEFAULT 'domain')");
        jdbc.update("INSERT INTO metric_view(id, domain_id, status, created_by, coauthor_ids) VALUES ('generated', 'domain', 'PUBLISHED', 'workflow-author', '[]')");
        jdbc.update("INSERT INTO metric_view(id, domain_id, status, created_by, coauthor_ids) VALUES ('pending', 'domain', 'PENDING_REVIEW', 'author', '[]')");
        jdbc.update("INSERT INTO metric_view (id, domain_id, status, created_by, coauthor_ids, scope)"
                + " VALUES ('personal', 'domain', 'PUBLISHED', 'author', '[]', 'personal')");
        jdbc.update("INSERT INTO function (id, domain_id, operation, published, created_by, coauthor_ids, scope)"
                + " VALUES ('personal', 'domain', 'OPERATION_READ', false, 'author', '[]', 'personal')");
        for (Kind kind : List.of(Kind.METRIC, Kind.READ_FUNCTION)) {
            var personal = new ObjectTarget("domain", kind, "personal");
            assertFalse(store.registeredTarget(personal));
            assertTrue(store.storedOwnerFacts(personal).personal());
            assertFalse(store.publishedObjectFacts("domain", kind).containsKey("personal"));
        }
        var generated = new ObjectTarget("domain", Kind.METRIC, "generated");
        assertTrue(store.registeredTarget(generated));
        assertEquals(new OwnerFacts("workflow-author", DefinitionState.PUBLISHED), store.storedOwnerFacts(generated));
        assertEquals(DefinitionState.DRAFT, store.storedOwnerFacts(new ObjectTarget("domain", Kind.METRIC, "pending")).state());
        assertFalse(store.registeredTarget(new ObjectTarget("another-domain", Kind.METRIC, "generated")));
    }

    @Test
    void retainedProductFunctionIsRestoredAsAReadGrantWithoutChangingWriteValidation() {
        jdbc.execute("CREATE TABLE function (id text, domain_id text, operation text, scope text DEFAULT 'domain')");
        jdbc.update("INSERT INTO function(id, domain_id, operation) VALUES ('product', 'domain', 'OPERATION_PRODUCT')");
        var policies = new AuthorizationPolicies(store, null, null, null, null);
        var legacy = new ObjectGrant("editors", new ObjectTarget("domain", Kind.READ_FUNCTION, "product"), Verb.USE, null);
        var write = new ObjectGrant("editors", new ObjectTarget("domain", Kind.WRITE_FUNCTION, "product"), Verb.EDIT, null);

        assertThrows(AuthorizationPolicies.InvalidGrantTarget.class, () -> policies.prepareObjectGrantRestore(legacy, false));
        assertThrows(AuthorizationPolicies.InvalidGrantTarget.class, () -> policies.prepareObjectGrantRestore(write, true));
        policies.restoreObjectGrants("domain", "editors", List.of(policies.prepareObjectGrantRestore(legacy, true)));
        assertEquals(List.of(legacy), store.policyObjectGrants("domain", "editors"));
        assertTrue(store.effectivePolicyObjectGrants("domain", "editors").isEmpty());
    }

    @Test
    void effectiveFunctionGrantsExcludeMissingTargetsAndDirectionMismatchesWhileRawRowsRemainEditable() {
        jdbc.execute("CREATE TABLE function (id text, domain_id text, operation text, scope text DEFAULT 'domain')");
        jdbc.update("INSERT INTO function(id, domain_id, operation) VALUES ('reader', 'domain', ?), ('writer', 'domain', ?)",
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
