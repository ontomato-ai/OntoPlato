package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationAccess;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalogUpgrade;
import io.ontomato.dataengine.applications.ApplicationIconCatalog;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.impl.SysPostDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRolePostRltDaoJdbcImpl;
import io.ontomato.dataengine.episteme.EpistemeActions;
import io.ontomato.dataengine.episteme.EpistemeGovernance;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Key;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

class OfflineEntryDependencyPostgresTest {
    @Test
    void applyEntryDependenciesAfterRegisteringBuiltinsInAnEmptyApplicationCatalog() throws Exception {
        try (var database = new PostgresTestDatabase()) {
            var jdbc = database.open();
            for (var row : List.of(SysDomain.class, SysRole.class, SysPost.class, SysRolePostRlt.class)) {
                jdbc.execute(AbsJdbcBaseDao.get(row).ddl());
            }
            String domain = "domain";
            jdbc.update("INSERT INTO sys_domain(id) VALUES (?)", domain);
            var json = new ObjectMapper();
            var transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));
            var members = new DomainMemberPolicy(jdbc);
            var links = new SysRolePostRltDaoJdbcImpl(jdbc);
            var posts = new PostSvcImpl(new SysPostDaoJdbcImpl(jdbc), null, links, members);
            new AuthorizationSchemaUpgrade(jdbc, new SysRoleDaoJdbcImpl(jdbc), posts, links).run();
            new ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
            new GovernedProductStorageSchema(jdbc).createTables();
            var objects = new GovernedProductStore(jdbc, json);
            var grants = new JdbcAuthorizationStore(jdbc, members);
            var access = new ApplicationAccess(null, new ApplicationRegistry(), grants, null, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
            var builtinProducts = new BuiltinProductCatalog(json);
            var catalog = new ApplicationCatalog(jdbc, transactions, access, "{}", new ApplicationIconCatalog(json),
                    mock(SaTokenIdentityService.class), mock(MemberPrincipalDirectory.class), null, new GovernedPanelLookup(objects, builtinProducts));
            AuthorizationStoreTestWiring.connectRegistry(grants, jdbc, transactions, json, catalog, builtinProducts);
            var dependencies = new GovernedEntryDependencies(catalog, objects, builtinProducts,
                    new PlatformComponentPackageStore(jdbc, json), mock(ActionDao.class), mock(MetricViewDao.class),
                    mock(FunctionDao.class), mock(WorkflowDao.class), json);
            var policies = new ApplicationEntryPolicies(members, grants, posts, links, dependencies,
                    mock(PresetAgentInitializer.class));
            var entry = Set.of("browser/browser-data");
            assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM sys_application", Integer.class));
            assertTrue(dependencies.readRegistered(domain, entry).isEmpty());

            var builtins = new ApplicationCatalogUpgrade.Builtins(catalog);
            builtins.reconcile();
            jdbc.update("UPDATE sys_application SET updated_at = TIMESTAMPTZ '2000-01-01 00:00:00+00' WHERE id = 'browser'");
            var updatedAt = jdbc.queryForObject("SELECT updated_at FROM sys_application WHERE id = 'browser'",
                    java.time.OffsetDateTime.class);
            String catalogueRows = """
                    SELECT to_jsonb(app)::text AS row_data, app.xmin::text AS row_version
                    FROM sys_application app ORDER BY app.id
                    """;
            var registered = jdbc.queryForList(catalogueRows);
            builtins.reconcile();
            assertEquals(registered, jdbc.queryForList(catalogueRows));
            jdbc.update("UPDATE sys_application SET names = '{}'::jsonb WHERE id = 'browser'");
            builtins.reconcile();
            assertTrue(jdbc.queryForObject("SELECT updated_at FROM sys_application WHERE id = 'browser'",
                    java.time.OffsetDateTime.class).isAfter(updatedAt));
            // Use the same domain-kind lookup as the offline conversion for the pre-existing preset row.
            String presetId = "domain-regular-agent";
            objects.insert(new Key(domain, ProductStorageTypes.Kind.AGENT, presetId), null, "Assistant", "ACTIVE",
                    1, "{\"kind\":\"regular\",\"sortOrder\":0}", null, null, false);
            String policyId = members.require(domain).policyId();
            transactions.executeWithoutResult(tx -> policies.grantEntryDependencies(domain, policyId, entry));

            assertFalse(grants.objectGrants(new ObjectTarget(domain, Kind.PANEL, "builtin-product-platform-frame"),
                    Verb.USE, Set.of(policyId)).isEmpty());
            assertFalse(grants.objectGrants(new ObjectTarget(domain, Kind.AGENT, presetId),
                    Verb.USE, Set.of(policyId)).isEmpty());
        }
    }

    @Test
    void builtinStartupReconciliationBackfillsNewDependenciesWithoutRestoringManualRevocations() throws Exception {
        try (var database = new PostgresTestDatabase()) {
            var jdbc = database.open();
            for (var row : List.of(SysDomain.class, SysRole.class, SysPost.class, SysRolePostRlt.class)) {
                jdbc.execute(AbsJdbcBaseDao.get(row).ddl());
            }
            String domain = "domain";
            jdbc.update("INSERT INTO sys_domain(id) VALUES (?)", domain);
            var json = new ObjectMapper();
            var transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));
            var members = new DomainMemberPolicy(jdbc);
            var links = new SysRolePostRltDaoJdbcImpl(jdbc);
            var posts = new PostSvcImpl(new SysPostDaoJdbcImpl(jdbc), null, links, members);
            new AuthorizationSchemaUpgrade(jdbc, new SysRoleDaoJdbcImpl(jdbc), posts, links).run();
            new ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
            new GovernedProductStorageSchema(jdbc).createTables();
            var objects = new GovernedProductStore(jdbc, json);
            var grants = new JdbcAuthorizationStore(jdbc, members);
            var access = new ApplicationAccess(null, new ApplicationRegistry(), grants, null, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
            var builtinProducts = new BuiltinProductCatalog(json);
            var catalog = new ApplicationCatalog(jdbc, transactions, access, "{}", new ApplicationIconCatalog(json),
                    mock(SaTokenIdentityService.class), mock(MemberPrincipalDirectory.class), null, new GovernedPanelLookup(objects, builtinProducts));
            AuthorizationStoreTestWiring.connectRegistry(grants, jdbc, transactions, json, catalog, builtinProducts);
            var dependencies = new GovernedEntryDependencies(catalog, objects, builtinProducts,
                    new PlatformComponentPackageStore(jdbc, json), mock(ActionDao.class), mock(MetricViewDao.class),
                    mock(FunctionDao.class), mock(WorkflowDao.class), json);
            var policies = new ApplicationEntryPolicies(members, grants, posts, links, dependencies,
                    mock(PresetAgentInitializer.class), jdbc, transactions);

            String policyId = members.require(domain).policyId();
            var entryTarget = new ObjectTarget(domain, Kind.ENTRY, "agents/agents-agent-detail");
            var chatProjection = new ObjectTarget(domain, Kind.PROJECTION, "builtin-product-9c8d4f2a-7e31-4b9c-a512-3f6e9b2d4c81");
            grants.grantObject(new io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant(
                    policyId, entryTarget, Verb.ENTER, null));
            assertTrue(grants.objectGrants(chatProjection, Verb.USE, Set.of(policyId)).isEmpty());

            // 1. First startup reconciliation on an upgraded domain backfills R58's new built-in projection.
            var builtins = new ApplicationCatalogUpgrade.Builtins(catalog, policies);
            builtins.reconcile();
            assertFalse(grants.objectGrants(chatProjection, Verb.USE, Set.of(policyId)).isEmpty());

            // 2. Admin manually removes the projection; a same-version restart does NOT re-add it.
            grants.revokeObject(new io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant(
                    policyId, chatProjection, Verb.USE, null));
            assertTrue(grants.objectGrants(chatProjection, Verb.USE, Set.of(policyId)).isEmpty());
            builtins.reconcile();
            assertTrue(grants.objectGrants(chatProjection, Verb.USE, Set.of(policyId)).isEmpty());

            // 3. Simulating a new version adding the projection (absent from prior baseline) backfills it again.
            jdbc.update("DELETE FROM builtin_entry_dependency_baseline WHERE entry_key = ? AND object_key = ?",
                    "agents/agents-agent-detail", chatProjection.id());
            builtins.reconcile();
            assertFalse(grants.objectGrants(chatProjection, Verb.USE, Set.of(policyId)).isEmpty());
        }
    }

    @Test
    void epistemeOperatorReconciliationExpandsFrameDependencyAndAdmitsRestrictedSubject() throws Exception {
        try (var database = new PostgresTestDatabase()) {
            var jdbc = database.open();
            for (var row : List.of(SysDomain.class, SysRole.class, SysPost.class, SysRolePostRlt.class)) {
                jdbc.execute(AbsJdbcBaseDao.get(row).ddl());
            }
            String domain = "domain";
            jdbc.update("INSERT INTO sys_domain(id) VALUES (?)", domain);
            var json = new ObjectMapper();
            var transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));
            var members = new DomainMemberPolicy(jdbc);
            var postDao = new SysPostDaoJdbcImpl(jdbc);
            var roleDao = new SysRoleDaoJdbcImpl(jdbc);
            var links = new SysRolePostRltDaoJdbcImpl(jdbc);
            var posts = new PostSvcImpl(postDao, null, links, members);
            new AuthorizationSchemaUpgrade(jdbc, roleDao, posts, links).run();
            new ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
            new GovernedProductStorageSchema(jdbc).createTables();
            var objects = new GovernedProductStore(jdbc, json);
            var grants = new JdbcAuthorizationStore(jdbc, members);
            var subjects = mock(AuthorizationSubjects.class);
            when(subjects.resolveRoles(domain, "restricted-user")).thenReturn(
                    new RoleResolution(Set.of("restricted-role"), Set.of(), List.of(), Set.of(), Map.of(), false));
            var authorization = new AuthorizationService(subjects, grants, null, null, null);
            var access = new ApplicationAccess(null, new ApplicationRegistry(), grants, null, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
            var builtinProducts = new BuiltinProductCatalog(json);
            var catalog = new ApplicationCatalog(jdbc, transactions, access, "{}", new ApplicationIconCatalog(json),
                    mock(SaTokenIdentityService.class), mock(MemberPrincipalDirectory.class), authorization,
                    new GovernedPanelLookup(objects, builtinProducts));
            AuthorizationStoreTestWiring.connectRegistry(grants, jdbc, transactions, json, catalog, builtinProducts);
            var dependencies = new GovernedEntryDependencies(catalog, objects, builtinProducts,
                    new PlatformComponentPackageStore(jdbc, json), mock(ActionDao.class), mock(MetricViewDao.class),
                    mock(FunctionDao.class), mock(WorkflowDao.class), json);
            var entryPolicies = new ApplicationEntryPolicies(members, grants, posts, links, dependencies,
                    mock(PresetAgentInitializer.class), jdbc, transactions);

            // Populate built-in applications and baseline first, mirroring an already-upgraded domain.
            new ApplicationCatalogUpgrade.Builtins(catalog, entryPolicies).reconcile();

            // Create a legacy Episteme operators policy that has the entry grant but lacks its frame panel dependency.
            var restrictedRole = new SysRole();
            restrictedRole.setId("restricted-role");
            restrictedRole.setDomainId(domain);
            restrictedRole.setRoleName("Restricted Episteme");
            restrictedRole.setRoleType(0);
            roleDao.insert(restrictedRole);
            var operatorPost = new SysPost();
            operatorPost.setDomainId(domain);
            operatorPost.setPostName(EpistemeGovernance.OPERATOR_POLICY_NAME);
            operatorPost.setPostType(PolicyTypes.OBJECT);
            operatorPost.setFullData(0);
            String operatorPolicyId = posts.saveOrUpdate(operatorPost);
            links.insert(SysRolePostRlt.builder()
                    .id("link-restricted-episteme")
                    .roleId(restrictedRole.getId())
                    .postId(operatorPolicyId)
                    .postType(PolicyTypes.OBJECT)
                    .build());
            grants.grantObject(new ObjectGrant(operatorPolicyId,
                    ApplicationCatalog.entryTarget(domain, "episteme", "episteme"), Verb.ENTER, null));

            var restrictedUser = new QueryAccessService.GrantUser("restricted-user", domain);
            var frameTarget = new ObjectTarget(domain, Kind.PANEL, ApplicationCatalog.DEFAULT_FRAME_PANEL_ID);
            assertTrue(grants.objectGrants(frameTarget, Verb.USE, Set.of(operatorPolicyId)).isEmpty());
            assertFalse(catalog.canEnter("episteme", restrictedUser));

            var actions = mock(EpistemeActions.class);
            when(actions.enabledOperations()).thenReturn(List.of());
            var governance = new EpistemeGovernance(posts, postDao, links, null, grants, roleDao,
                    mock(PostPermissionSvc.class), actions, entryPolicies);

            // Startup reconciliation backfills the expanded frame dependency on existing domains.
            var first = governance.reconcile(domain, Map.of());
            assertTrue(first.changed());
            assertEquals(1, first.addedOperatorGrants());
            assertEquals(0, first.removedOperatorGrants());
            assertFalse(grants.objectGrants(frameTarget, Verb.USE, Set.of(operatorPolicyId)).isEmpty());
            assertTrue(catalog.canEnter("episteme", restrictedUser));

            // Subsequent reconciliation is idempotent with zero writes.
            var second = governance.reconcile(domain, Map.of());
            assertFalse(second.changed());
            assertEquals(0, second.addedOperatorGrants());
            assertEquals(0, second.removedOperatorGrants());
        }
    }
}
