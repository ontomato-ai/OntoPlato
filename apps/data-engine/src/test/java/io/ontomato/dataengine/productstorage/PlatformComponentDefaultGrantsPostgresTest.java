package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind;
import static io.ontomato.dataengine.productstorage.ProductStorageTypes.Key;
import static io.ontomato.dataengine.productstorage.ProductStorageTypes.Reference;
import static io.ontomato.dataengine.productstorage.ProductStorageTypes.TargetKind;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationAccess;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalogUpgrade;
import io.ontomato.dataengine.applications.ApplicationIconCatalog;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.impl.SysPostDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRolePostRltDaoJdbcImpl;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.DeleteInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.Failure;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.GetInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.SaveInput;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Real PostgreSQL verification of the single default grant rule for official SDK built-in
 * components and Java-owned platform shared component packages across upgraded domains,
 * new domains, upgrades, admin revocations, reference protection, and uninstallation.
 */
class PlatformComponentDefaultGrantsPostgresTest {
    private static final String DOMAIN_A = "dom-a";
    private static final String DOMAIN_B = "dom-b";
    private static final String DOMAIN_C = "dom-c";
    private static final String DIGEST_V1 = "1".repeat(64);
    private static final String DIGEST_V2 = "2".repeat(64);

    private final PostgresTestDatabase database = new PostgresTestDatabase();
    private final ObjectMapper json = new ObjectMapper();
    private JdbcTemplate jdbc;
    private TransactionTemplate transactions;
    private DomainMemberPolicy domainMemberPolicy;
    private SysRoleDaoJdbcImpl roleDao;
    private SysRolePostRltDaoJdbcImpl rolePostDao;
    private PostSvcImpl postSvc;
    private JdbcAuthorizationStore authStore;
    private AuthorizationPolicies policies;
    private BuiltinProductCatalog builtinProducts;
    private GovernedProductStore productStore;
    private PlatformComponentPackageStore platformPackages;
    private GovernedProductStorageService productStorage;
    private ApplicationCatalog applicationCatalog;
    private ApplicationEntryPolicies entryPolicies;
    private PlatformComponentPackageService platformPackageService;

    @BeforeEach
    void open() throws Exception {
        jdbc = database.open();
        transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));

        for (Class<? extends Entity> entity : List.of(
                SysDomain.class, SysUser.class, SysDomainMembership.class,
                SysRole.class, SysPost.class, SysRolePostRlt.class, SysRoleUserRlt.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(entity).ddl());
        }
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, 'Domain A', '')", DOMAIN_A);
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, 'Domain B', '')", DOMAIN_B);

        var postDao = new SysPostDaoJdbcImpl(jdbc);
        roleDao = new SysRoleDaoJdbcImpl(jdbc);
        rolePostDao = new SysRolePostRltDaoJdbcImpl(jdbc);
        domainMemberPolicy = new DomainMemberPolicy(jdbc);
        postSvc = new PostSvcImpl(postDao, null, rolePostDao, domainMemberPolicy);
        new AuthorizationSchemaUpgrade(jdbc, roleDao, postSvc, rolePostDao).run();
        new ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
        GovernedProductStorageSchema.ensureTables(jdbc);

        var auditLogDao = new AuditLogDao();
        ReflectionTestUtils.setField(auditLogDao, "jdbcTemplate", jdbc);
        auditLogDao.initIndex();

        authStore = new JdbcAuthorizationStore(jdbc, domainMemberPolicy);
        var operations = new ManagementOperations(List.of(new ObjectSave()));
        var authorization = new AuthorizationService(mock(AuthorizationSubjects.class), authStore, operations, null, null);
        policies = new AuthorizationPolicies(authStore, operations, authorization, null, null);

        builtinProducts = new BuiltinProductCatalog(json);
        productStore = new GovernedProductStore(jdbc, json);
        platformPackages = new PlatformComponentPackageStore(jdbc, json);
        var installations = new MarketInstallationStore(jdbc, json);
        var access = new ApplicationAccess(null, new ApplicationRegistry(), authStore, null, installations);
        applicationCatalog = new ApplicationCatalog(jdbc, transactions, access, "{}",
                new ApplicationIconCatalog(json), mock(SaTokenIdentityService.class),
                mock(MemberPrincipalDirectory.class), authorization,
                new GovernedPanelLookup(productStore, builtinProducts));
        productStorage = new GovernedProductStorageService(
                productStore, transactions, builtinProducts, platformPackages,
                authorization, policies, applicationCatalog, auditLogDao, installations);
        AuthorizationStoreTestWiring.connect(authStore, applicationCatalog, productStorage, installations);

        var dependencies = new GovernedEntryDependencies(applicationCatalog, productStore, builtinProducts,
                platformPackages, mock(ActionDao.class), mock(MetricViewDao.class),
                mock(FunctionDao.class), mock(WorkflowDao.class), json);
        var presetAgents = mock(PresetAgentInitializer.class);
        entryPolicies = new ApplicationEntryPolicies(
                domainMemberPolicy, authStore, postSvc, rolePostDao, dependencies,
                presetAgents, jdbc, transactions, builtinProducts, platformPackages);
        platformPackageService = new PlatformComponentPackageService(
                platformPackages, productStorage, policies, entryPolicies,
                new MarketInstallationStore(jdbc, json), jdbc, transactions, json);
    }

    @AfterEach
    void close() {
        database.close();
    }

    @Test
    void unifiedDefaultGrantRuleCoversUpgradedDomainsPlatformPackagesNewDomainsAndUninstall() throws Exception {
        String policyA = domainMemberPolicy.require(DOMAIN_A).policyId();
        String policyB = domainMemberPolicy.require(DOMAIN_B).policyId();
        var allSdkIds = builtinProducts.list(Kind.COMPONENT).stream().map(BuiltinProductCatalog.Item::id).toList();
        assertTrue(allSdkIds.size() >= 60, "Expected full official SDK component catalogue");
        assertTrue(allSdkIds.containsAll(List.of(
                "@ontomato/sdk:EChart", "@ontomato/sdk:TwoPaneLayout",
                "@ontomato/sdk:MarkdownView", "@ontomato/sdk:FormFields")));

        // 1. First startup reconciliation on upgraded domains grants ALL official SDK components to domain_member_default.
        var builtins = new ApplicationCatalogUpgrade.Builtins(applicationCatalog, entryPolicies);
        builtins.reconcile();
        for (String sdkId : allSdkIds) {
            assertTrue(hasComponentUse(DOMAIN_A, policyA, sdkId), "Domain A missing SDK component " + sdkId);
            assertTrue(hasComponentUse(DOMAIN_B, policyB, sdkId), "Domain B missing SDK component " + sdkId);
        }

        // 2. Admin manually revokes EChart in Domain A; restarting does NOT restore it, while Domain B retains it.
        var echartA = new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, "@ontomato/sdk:EChart");
        authStore.revokeObject(new ObjectGrant(policyA, echartA, Verb.USE, null));
        assertFalse(hasComponentUse(DOMAIN_A, policyA, "@ontomato/sdk:EChart"));
        builtins.reconcile();
        assertFalse(hasComponentUse(DOMAIN_A, policyA, "@ontomato/sdk:EChart"));
        assertTrue(hasComponentUse(DOMAIN_B, policyB, "@ontomato/sdk:EChart"));

        // 3. Simulating a future version adding FormFields (removed from baseline) grants ONLY FormFields, keeping EChart revoked.
        authStore.revokeObject(new ObjectGrant(policyA,
                new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, "@ontomato/sdk:FormFields"), Verb.USE, null));
        jdbc.update("DELETE FROM builtin_entry_dependency_baseline WHERE entry_key = ? AND object_key = ?",
                "__platform_component_default__", "@ontomato/sdk:FormFields");
        builtins.reconcile();
        assertTrue(hasComponentUse(DOMAIN_A, policyA, "@ontomato/sdk:FormFields"));
        assertFalse(hasComponentUse(DOMAIN_A, policyA, "@ontomato/sdk:EChart"));

        // 4. Platform shared package install grants all members to every existing domain's domain_member_default.
        var v1 = choraRelease("1.0.0", DIGEST_V1, List.of("chora:Card", "chora:Editor"));
        assertNull(platformPackageService.get(new GetInput("chora")).release());
        var savedV1 = platformPackageService.save(new SaveInput(null, v1)).release();
        assertEquals(DIGEST_V1, savedV1.get("digest").asText());
        assertEquals(1, platformPackageService.list().releases().size());
        assertTrue(productStorage.registered(DOMAIN_A, Kind.COMPONENT, "chora:Card"));
        assertTrue(productStorage.registered(DOMAIN_B, Kind.COMPONENT, "chora:Editor"));
        for (String member : List.of("chora:Card", "chora:Editor")) {
            assertTrue(hasComponentUse(DOMAIN_A, policyA, member));
            assertTrue(hasComponentUse(DOMAIN_B, policyB, member));
        }

        // Stale expectedDigest fails with 409 REVISION_CONFLICT.
        var stale = assertThrows(Failure.class, () -> platformPackageService.save(new SaveInput("f".repeat(64), v1)));
        assertEquals(HttpStatus.CONFLICT, stale.status);
        assertEquals("REVISION_CONFLICT", stale.code);

        // 5. Domain A revokes chora:Card; Domain B additionally grants chora:Editor on a custom policy.
        authStore.revokeObject(new ObjectGrant(policyA,
                new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, "chora:Card"), Verb.USE, null));
        String customPolicyB = createObjectPolicy(DOMAIN_B, "Custom Editor Policy");
        authStore.grantObject(new ObjectGrant(customPolicyB,
                new ObjectTarget(DOMAIN_B, AuthorizationTypes.Kind.COMPONENT, "chora:Editor"), Verb.USE, null));

        // 6. Upgrade removing chora:Editor while a projection in Domain B references it fails with 409 OBJECT_IN_USE.
        var v2 = choraRelease("2.0.0", DIGEST_V2, List.of("chora:Card", "chora:Map"));
        var projKey = new Key(DOMAIN_B, Kind.PROJECTION, "proj-chora-editor");
        productStore.insert(projKey, "owner", "Editor Projection", "ACTIVE", 1, "{}", null, null, false);
        productStore.replaceReferences(projKey, List.of(new Reference(TargetKind.COMPONENT, "chora:Editor", "projection.component")));

        var blockedUpgrade = assertThrows(Failure.class, () -> platformPackageService.save(new SaveInput(DIGEST_V1, v2)));
        assertEquals(HttpStatus.CONFLICT, blockedUpgrade.status);
        assertEquals("OBJECT_IN_USE", blockedUpgrade.code);
        assertNotNull(blockedUpgrade.usedBy);
        assertEquals(1, blockedUpgrade.usedBy.projections().size());
        assertEquals("proj-chora-editor", blockedUpgrade.usedBy.projections().getFirst().id());

        // Remove the reference and upgrade to v2:
        // - chora:Card revocation in Domain A is preserved
        // - chora:Map (newly registered) is granted to Domain A & Domain B
        // - chora:Editor (removed) is retired from ALL policies across ALL domains
        productStore.delete(projKey);
        var savedV2 = platformPackageService.save(new SaveInput(DIGEST_V1, v2)).release();
        assertEquals(DIGEST_V2, savedV2.get("digest").asText());
        assertFalse(hasComponentUse(DOMAIN_A, policyA, "chora:Card"));
        assertTrue(hasComponentUse(DOMAIN_B, policyB, "chora:Card"));
        assertTrue(hasComponentUse(DOMAIN_A, policyA, "chora:Map"));
        assertTrue(hasComponentUse(DOMAIN_B, policyB, "chora:Map"));
        assertFalse(hasComponentUse(DOMAIN_A, policyA, "chora:Editor"));
        assertFalse(hasComponentUse(DOMAIN_B, policyB, "chora:Editor"));
        assertFalse(hasComponentUse(DOMAIN_B, customPolicyB, "chora:Editor"));
        assertEquals(0, jdbc.queryForObject(
                "SELECT count(*) FROM object_policy_grant WHERE target_kind = 'COMPONENT' AND target_key = 'chora:Editor'",
                Integer.class));
        assertFalse(productStorage.registered(DOMAIN_A, Kind.COMPONENT, "chora:Editor"));
        assertTrue(productStorage.registered(DOMAIN_A, Kind.COMPONENT, "chora:Map"));

        // 7. New domain created AFTER chora v2 is installed receives all 62 SDK components AND current chora v2 members.
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, 'Domain C', '')", DOMAIN_C);
        DomainMemberPolicy.create(DOMAIN_C, roleDao, postSvc, rolePostDao);
        String userRoleC = createRole(DOMAIN_C, "user");
        String adminRoleC = createRole(DOMAIN_C, "admin");
        transactions.executeWithoutResult(tx -> entryPolicies.initializeDomain(DOMAIN_C, userRoleC, adminRoleC));
        String policyC = domainMemberPolicy.require(DOMAIN_C).policyId();
        for (String sdkId : allSdkIds) {
            assertTrue(hasComponentUse(DOMAIN_C, policyC, sdkId), "Domain C missing SDK component " + sdkId);
        }
        assertTrue(hasComponentUse(DOMAIN_C, policyC, "chora:Card"));
        assertTrue(hasComponentUse(DOMAIN_C, policyC, "chora:Map"));
        assertFalse(hasComponentUse(DOMAIN_C, policyC, "chora:Editor"));

        // 8. Uninstall blocked while referenced by a panel; once unreferenced, deletes registration and retires ALL grants.
        var panelKey = new Key(DOMAIN_C, Kind.PANEL, "panel-chora-map");
        productStore.insert(panelKey, "owner", "Map Panel", "ACTIVE", 1, "{}", null, null, false);
        productStore.replaceReferences(panelKey, List.of(new Reference(TargetKind.COMPONENT, "chora:Map", "member.component")));

        var blockedDelete = assertThrows(Failure.class,
                () -> platformPackageService.delete(new DeleteInput("chora", DIGEST_V2)));
        assertEquals(HttpStatus.CONFLICT, blockedDelete.status);
        assertEquals("OBJECT_IN_USE", blockedDelete.code);

        productStore.delete(panelKey);
        platformPackageService.delete(new DeleteInput("chora", DIGEST_V2));
        assertNull(platformPackageService.get(new GetInput("chora")).release());
        assertTrue(platformPackageService.list().releases().isEmpty());
        assertFalse(productStorage.registered(DOMAIN_A, Kind.COMPONENT, "chora:Card"));
        assertFalse(productStorage.registered(DOMAIN_C, Kind.COMPONENT, "chora:Map"));
        assertEquals(0, jdbc.queryForObject(
                "SELECT count(*) FROM object_policy_grant WHERE target_kind = 'COMPONENT' AND target_key LIKE 'chora:%'",
                Integer.class));

        // 9. Re-installing chora treats its members as first registration again, granting to all domains.
        platformPackageService.save(new SaveInput(null, v2));
        for (String domain : List.of(DOMAIN_A, DOMAIN_B, DOMAIN_C)) {
            String policyId = domainMemberPolicy.require(domain).policyId();
            assertTrue(hasComponentUse(domain, policyId, "chora:Card"));
            assertTrue(hasComponentUse(domain, policyId, "chora:Map"));
        }
    }

    private boolean hasComponentUse(String domainId, String policyId, String componentId) {
        return !authStore.objectGrants(
                new ObjectTarget(domainId, AuthorizationTypes.Kind.COMPONENT, componentId),
                Verb.USE, Set.of(policyId)).isEmpty();
    }

    private String createRole(String domainId, String name) {
        var role = new SysRole();
        role.setDomainId(domainId);
        role.setRoleName(name);
        role.setRoleType("admin".equals(name) ? 1 : 0);
        return roleDao.insert(role);
    }

    private String createObjectPolicy(String domainId, String name) {
        var post = new SysPost();
        post.setDomainId(domainId);
        post.setPostName(name);
        post.setPostType(PolicyTypes.OBJECT);
        post.setFullData(0);
        post.setParentId("0");
        return postSvc.saveOrUpdate(post);
    }

    private JsonNode choraRelease(String version, String digest, List<String> componentIds) throws Exception {
        var root = json.createObjectNode();
        root.put("name", "chora");
        root.put("version", version);
        root.put("author", "Platform Team");
        root.put("digest", digest);
        var entries = root.putObject("entries");
        entries.put("chora", "dist/index.mjs");
        var components = root.putArray("components");
        for (String componentId : componentIds) {
            String exportName = componentId.substring(componentId.indexOf(':') + 1);
            var item = components.addObject();
            item.put("componentId", componentId);
            item.put("module", "chora");
            item.put("exportName", exportName);
            item.put("meaning", exportName + " component");
        }
        return root;
    }
}
