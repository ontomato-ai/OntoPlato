package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationAccess;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalogUpgrade;
import io.ontomato.dataengine.applications.ApplicationIconCatalog;
import io.ontomato.dataengine.core.bean.Entity;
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
import io.ontomato.dataengine.episteme.EpistemeGovernance;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import io.ontomato.dataengine.service.authorization.PresetAgentRolePolicies;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Real PostgreSQL verification of incremental built-in entry default grant reconciliation across
 * existing domains, manual admin revocations, emptied canonical default policies, newly created
 * domains, and 4.1.9-upgraded domains.
 */
class BuiltinEntryDefaultGrantsPostgresTest {
    private static final String RAIL_DEFAULTS = "settings/rail-defaults";
    private static final String SANDBOX_EGRESS = "settings/sandbox-egress";
    private static final String AUDIT_LOG = "settings/audit-log";
    private static final String RAIL_DEFAULTS_PANEL = "builtin-product-rail-defaults";
    private static final String SANDBOX_EGRESS_PANEL = "builtin-product-sandbox-egress";
    private static final String ADMIN_BASELINE_KEY = "__builtin_entry_default__:ADMIN";
    private static final String LEGACY_ADMIN_POLICY_NAME = "升级保留的域管理员对象权限";

    private final PostgresTestDatabase database = new PostgresTestDatabase();
    private final ObjectMapper json = new ObjectMapper();
    private JdbcTemplate jdbc;
    private TransactionTemplate transactions;
    private DomainMemberPolicy domainMemberPolicy;
    private SysRoleDaoJdbcImpl roleDao;
    private SysRolePostRltDaoJdbcImpl rolePostDao;
    private PostSvcImpl postSvc;
    private JdbcAuthorizationStore authStore;
    private GovernedProductStore productStore;
    private BuiltinProductCatalog builtinProducts;
    private ApplicationCatalog applicationCatalog;
    private PresetAgentInitializer presetAgentInitializer;
    private ApplicationEntryPolicies entryPolicies;
    private ApplicationCatalogUpgrade.Builtins builtins;

    @BeforeEach
    void open() throws Exception {
        jdbc = database.open();
        transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));

        for (Class<? extends Entity> entity : List.of(SysDomain.class, SysRole.class, SysPost.class, SysRolePostRlt.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(entity).ddl());
        }

        var postDao = new SysPostDaoJdbcImpl(jdbc);
        roleDao = new SysRoleDaoJdbcImpl(jdbc);
        rolePostDao = new SysRolePostRltDaoJdbcImpl(jdbc);
        domainMemberPolicy = new DomainMemberPolicy(jdbc);
        postSvc = new PostSvcImpl(postDao, null, rolePostDao, domainMemberPolicy);
        new AuthorizationSchemaUpgrade(jdbc, roleDao, postSvc, rolePostDao).run();
        new ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
        GovernedProductStorageSchema.ensureTables(jdbc);

        authStore = new JdbcAuthorizationStore(jdbc, domainMemberPolicy);
        builtinProducts = new BuiltinProductCatalog(json);
        productStore = new GovernedProductStore(jdbc, json);
        var platformPackages = new PlatformComponentPackageStore(jdbc, json);
        var access = new ApplicationAccess(null, new ApplicationRegistry(), authStore, null, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
        applicationCatalog = new ApplicationCatalog(jdbc, transactions, access, "{}",
                new ApplicationIconCatalog(json), mock(SaTokenIdentityService.class),
                mock(MemberPrincipalDirectory.class), null,
                new GovernedPanelLookup(productStore, builtinProducts));
        AuthorizationStoreTestWiring.connectRegistry(authStore, jdbc, transactions, json, applicationCatalog, builtinProducts);
        var dependencies = new GovernedEntryDependencies(applicationCatalog, productStore, builtinProducts,
                platformPackages, mock(ActionDao.class), mock(MetricViewDao.class),
                mock(FunctionDao.class), mock(WorkflowDao.class), json);
        var presetAgentRolePolicies = new PresetAgentRolePolicies(jdbc, authStore, postSvc, rolePostDao);
        var presetAgentPolicies = new PresetAgentPolicies(authStore, presetAgentRolePolicies);
        presetAgentInitializer = new PresetAgentInitializer(
                productStore, transactions, new PresetAgentCatalog(json), presetAgentPolicies);
        entryPolicies = new ApplicationEntryPolicies(
                domainMemberPolicy, authStore, postSvc, rolePostDao, dependencies,
                presetAgentInitializer, jdbc, transactions, builtinProducts, platformPackages);
        builtins = new ApplicationCatalogUpgrade.Builtins(applicationCatalog, entryPolicies);
    }

    @AfterEach
    void close() {
        database.close();
    }

    @Test
    void existingDomainsBackfillNewBuiltinEntriesIntoSamePolicyAsNewDomainsAndPreserveRevocations() throws Exception {
        // 1. Existing 5.0 domain whose admin role has lower-ID Episteme operators and Preset agents policies
        //    alongside the canonical administrator policy (missing rail-defaults & sandbox-egress).
        String domStandard = "dom-existing-standard";
        insertDomain(domStandard);
        String adminRoleStd = createRole(domStandard, "admin", 1);
        String userRoleStd = createRole(domStandard, "user", 0);
        String epistemeStd = createLinkedPolicy(domStandard, "0001-episteme", EpistemeGovernance.OPERATOR_POLICY_NAME,
                PolicyTypes.OBJECT, adminRoleStd);
        String presetAgentsStd = createLinkedPolicy(domStandard, "0002-preset-agents", "Preset agents (admin)",
                PolicyTypes.OBJECT, adminRoleStd);
        String adminPolicyStd = createLinkedPolicy(domStandard, "0003-admin-entries", "Application entries (Administrator)",
                PolicyTypes.OBJECT, adminRoleStd);
        String userPolicyStd = createLinkedPolicy(domStandard, "0004-user-entries", "Application entries (User)",
                PolicyTypes.OBJECT, userRoleStd);
        String userMgmtStd = createLinkedPolicy(domStandard, "0005-user-mgmt", "Application read operations (User)",
                PolicyTypes.MANAGEMENT, userRoleStd);
        grantRawEntry(domStandard, epistemeStd, EpistemeGovernance.OPERATOR_ENTRY_ID);
        grantRawEntry(domStandard, adminPolicyStd, "settings/general-settings");
        grantRawEntry(domStandard, userPolicyStd, "browser/browser-data");

        // 2. Existing domain whose canonical administrator policy was emptied while another exclusive custom policy
        //    still holds an entry: canonical policy identity MUST still win over the custom policy.
        String domEmptiedCanonical = "dom-emptied-canonical";
        insertDomain(domEmptiedCanonical);
        String adminRoleEmptied = createRole(domEmptiedCanonical, "admin", 1);
        String customAdminEntryPolicy = createLinkedPolicy(domEmptiedCanonical, "0500-custom-admin", "Custom Admin Entries",
                PolicyTypes.OBJECT, adminRoleEmptied);
        String canonicalEmptiedPolicy = createLinkedPolicy(domEmptiedCanonical, "0501-canonical-admin",
                "Application entries (Administrator)", PolicyTypes.OBJECT, adminRoleEmptied);
        grantRawEntry(domEmptiedCanonical, customAdminEntryPolicy, "settings/general-settings");

        // 3. Existing older-naming domain: "Application entries (admin)" already holds rail-defaults WITHOUT its
        //    panel (simulating manual panel revocation), misses sandbox-egress, and has no "user" role.
        String domLegacyName = "dom-existing-legacy-name";
        insertDomain(domLegacyName);
        String adminRoleLegacy = createRole(domLegacyName, "admin", 1);
        String sharedOtherRole = createRole(domLegacyName, "custom-operator", 0);
        String adminPolicyLegacy = createLinkedPolicy(domLegacyName, "1001-admin", "Application entries (admin)",
                PolicyTypes.OBJECT, adminRoleLegacy);
        String adminPolicyLegacyDup = createLinkedPolicy(domLegacyName, "1002-admin-2", "Application entries (admin) (2)",
                PolicyTypes.OBJECT, adminRoleLegacy);
        String sharedCustomPolicy = createLinkedPolicy(domLegacyName, "1000-shared", "Shared Custom",
                PolicyTypes.OBJECT, adminRoleLegacy);
        linkPolicy(sharedOtherRole, sharedCustomPolicy, PolicyTypes.OBJECT);
        grantRawEntry(domLegacyName, adminPolicyLegacy, "settings/general-settings");
        grantRawEntry(domLegacyName, adminPolicyLegacy, RAIL_DEFAULTS);
        grantRawEntry(domLegacyName, adminPolicyLegacyDup, "settings/general-settings");
        grantRawEntry(domLegacyName, sharedCustomPolicy, "settings/general-settings");

        // 4. Existing domain where admin stripped the "user" role's entry policy, leaving only a custom action policy.
        String domUserStripped = "dom-user-stripped";
        insertDomain(domUserStripped);
        String adminRoleStripped = createRole(domUserStripped, "admin", 1);
        String userRoleStripped = createRole(domUserStripped, "user", 0);
        String adminPolicyStripped = createLinkedPolicy(domUserStripped, "2001-admin", "Application entries (Administrator)",
                PolicyTypes.OBJECT, adminRoleStripped);
        String userActionOnlyPolicy = createLinkedPolicy(domUserStripped, "2002-user-actions", "Custom Actions Only",
                PolicyTypes.OBJECT, userRoleStripped);
        grantRawEntry(domUserStripped, adminPolicyStripped, "settings/general-settings");

        // Pre-seed the entry dependency baseline for rail-defaults so the entry dependency step does not backfill its panel.
        builtins.reconcileCatalog();
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS builtin_entry_dependency_baseline (
                    entry_key VARCHAR(256) NOT NULL,
                    object_type VARCHAR(32) NOT NULL,
                    object_key VARCHAR(256) NOT NULL,
                    verb VARCHAR(32) NOT NULL,
                    PRIMARY KEY (entry_key, object_type, object_key, verb)
                )
                """);
        jdbc.update("""
                INSERT INTO builtin_entry_dependency_baseline (entry_key, object_type, object_key, verb)
                VALUES (?, 'PANEL', ?, 'USE')
                """, RAIL_DEFAULTS, RAIL_DEFAULTS_PANEL);

        // Startup order: preset agents reconcile first, then built-in catalog + entry/dependency defaults.
        presetAgentInitializer.reconcileAllDomains();
        builtins.reconcile();

        // Standard existing domain receives rail-defaults & sandbox-egress (+ panels) in Application entries (Administrator),
        // NOT in Episteme operators or Preset agents (admin).
        assertTrue(hasEntry(domStandard, domainMemberPolicy.require(domStandard).policyId(), "taxis/taxis"));
        assertTrue(hasEntry(domStandard, adminPolicyStd, RAIL_DEFAULTS));
        assertTrue(hasEntry(domStandard, adminPolicyStd, SANDBOX_EGRESS));
        assertTrue(hasPanelUse(domStandard, adminPolicyStd, RAIL_DEFAULTS_PANEL));
        assertTrue(hasPanelUse(domStandard, adminPolicyStd, SANDBOX_EGRESS_PANEL));
        assertFalse(hasEntry(domStandard, epistemeStd, RAIL_DEFAULTS));
        assertFalse(hasEntry(domStandard, epistemeStd, SANDBOX_EGRESS));
        assertFalse(hasEntry(domStandard, presetAgentsStd, RAIL_DEFAULTS));
        assertFalse(hasEntry(domStandard, presetAgentsStd, SANDBOX_EGRESS));
        var presetAgentIds = productStore.presetAgents(domStandard, List.of("regular")).stream()
                .map(ProductStorageTypes.StoredRecord::id).toList();
        assertFalse(presetAgentIds.isEmpty());
        assertFalse(authStore.objectGrants(new ObjectTarget(domStandard, Kind.AGENT, presetAgentIds.getFirst()),
                Verb.EDIT, Set.of(adminPolicyStd)).isEmpty());
        assertTrue(authStore.objectGrants(new ObjectTarget(domStandard, Kind.AGENT, presetAgentIds.getFirst()),
                Verb.EDIT, Set.of(epistemeStd)).isEmpty());

        // Emptied canonical administrator policy still wins over the entry-bearing custom policy.
        assertTrue(hasEntry(domEmptiedCanonical, canonicalEmptiedPolicy, RAIL_DEFAULTS));
        assertTrue(hasEntry(domEmptiedCanonical, canonicalEmptiedPolicy, SANDBOX_EGRESS));
        assertFalse(hasEntry(domEmptiedCanonical, customAdminEntryPolicy, SANDBOX_EGRESS));

        // Legacy-named domain receives sandbox-egress (+ panel) in "Application entries (admin)", does NOT re-add
        // the manually revoked panel for already-held rail-defaults, and never mutates duplicate or shared policies.
        assertTrue(hasEntry(domLegacyName, adminPolicyLegacy, RAIL_DEFAULTS));
        assertFalse(hasPanelUse(domLegacyName, adminPolicyLegacy, RAIL_DEFAULTS_PANEL));
        assertTrue(hasEntry(domLegacyName, adminPolicyLegacy, SANDBOX_EGRESS));
        assertTrue(hasPanelUse(domLegacyName, adminPolicyLegacy, SANDBOX_EGRESS_PANEL));
        assertFalse(hasEntry(domLegacyName, adminPolicyLegacyDup, SANDBOX_EGRESS));
        assertFalse(hasEntry(domLegacyName, sharedCustomPolicy, SANDBOX_EGRESS));

        // User-stripped domain does NOT receive user entries or a recreated user entry policy.
        assertTrue(policyEntries(domUserStripped, userActionOnlyPolicy).isEmpty());
        assertEquals(1, jdbc.queryForObject(
                "SELECT count(*) FROM sys_role_post_rlt WHERE role_id = ? AND post_type = ?",
                Integer.class, userRoleStripped, PolicyTypes.OBJECT));

        // 5. New administrators receive a wildcard; builtin reconciliation leaves old exact grants intact.
        String domNew = "dom-new";
        insertDomain(domNew);
        String adminRoleNew = createRole(domNew, "admin", 1);
        String userRoleNew = createRole(domNew, "user", 0);
        transactions.executeWithoutResult(tx -> entryPolicies.initializeDomain(domNew, userRoleNew, adminRoleNew));
        assertTrue(hasEntry(domNew, domainMemberPolicy.require(domNew).policyId(), "taxis/taxis"));
        String adminPolicyNew = jdbc.queryForObject("""
                SELECT p.id FROM sys_post p
                JOIN sys_role_post_rlt rp ON rp.post_id = p.id
                WHERE p.domain_id = ? AND rp.role_id = ? AND p.post_type = ?
                """, String.class, domNew, adminRoleNew, PolicyTypes.OBJECT);
        String userPolicyNew = jdbc.queryForObject("""
                SELECT p.id FROM sys_post p
                JOIN sys_role_post_rlt rp ON rp.post_id = p.id
                WHERE p.domain_id = ? AND rp.role_id = ? AND p.post_type = ?
                """, String.class, domNew, userRoleNew, PolicyTypes.OBJECT);
        String userMgmtNew = jdbc.queryForObject("""
                SELECT p.id FROM sys_post p
                JOIN sys_role_post_rlt rp ON rp.post_id = p.id
                WHERE p.domain_id = ? AND rp.role_id = ? AND p.post_type = ?
                """, String.class, domNew, userRoleNew, PolicyTypes.MANAGEMENT);

        assertEquals(Set.of("*"), policyEntries(domNew, adminPolicyNew));
        assertFalse(policyEntries(domStandard, adminPolicyStd).contains("*"));
        assertTrue(hasEntry(domStandard, adminPolicyStd, RAIL_DEFAULTS));
        assertTrue(hasEntry(domStandard, adminPolicyStd, SANDBOX_EGRESS));
        assertEquals(policyEntries(domNew, userPolicyNew), policyEntries(domStandard, userPolicyStd));
        assertEquals(
                policyEntries(domNew, domainMemberPolicy.require(domNew).policyId()),
                policyEntries(domStandard, domainMemberPolicy.require(domStandard).policyId()));
        assertEquals(
                authStore.managementOperations(domNew, Set.of(userMgmtNew)),
                authStore.managementOperations(domStandard, Set.of(userMgmtStd)));

        // 6. Admin manually revokes sandbox-egress in existing domain; same-version restart does NOT re-add it.
        revokeEntryAndPanel(domStandard, adminPolicyStd, SANDBOX_EGRESS, SANDBOX_EGRESS_PANEL);
        assertFalse(hasEntry(domStandard, adminPolicyStd, SANDBOX_EGRESS));
        builtins.reconcile();
        assertFalse(hasEntry(domStandard, adminPolicyStd, SANDBOX_EGRESS));
        assertFalse(hasPanelUse(domStandard, adminPolicyStd, SANDBOX_EGRESS_PANEL));
        assertTrue(hasEntry(domStandard, adminPolicyStd, RAIL_DEFAULTS));

        // 7. Simulated future version introducing settings/audit-log (absent from baseline) grants ONLY audit-log,
        //    leaving the manually revoked sandbox-egress revoked.
        authStore.revokeObject(new ObjectGrant(adminPolicyStd, new ObjectTarget(domStandard, Kind.ENTRY, AUDIT_LOG), Verb.ENTER, null));
        jdbc.update("DELETE FROM builtin_entry_dependency_baseline WHERE entry_key = ? AND object_key = ?",
                ADMIN_BASELINE_KEY, AUDIT_LOG);
        builtins.reconcile();
        assertTrue(hasEntry(domStandard, adminPolicyStd, AUDIT_LOG));
        assertFalse(hasEntry(domStandard, adminPolicyStd, SANDBOX_EGRESS));
    }

    @Test
    void legacy419UpgradedDomainPreservesPolicyIdentityBeforeGrantsAndBackfillsFutureEntries() throws Exception {
        String dom419 = "dom-419-upgraded";
        insertDomain(dom419);
        String adminRole = createRole(dom419, "admin", 1);
        String restrictedUserRole = createRole(dom419, "user", 0);

        // Mirrors real LegacyAuthorizationUpgrade.apply order: derived policy already has an entry,
        // legacy upgrade admin policy is created empty before presetAgentInitializer runs, and a
        // 4.1.9 role named "user" only holds browser/browser-data.
        String derivedAdminPolicy = createLinkedPolicy(dom419, "0001-derived-admin", "Administrators (objects)",
                PolicyTypes.OBJECT, adminRole);
        String upgradeAdminPolicy = createLinkedPolicy(dom419, "0002-upgrade-admin", LEGACY_ADMIN_POLICY_NAME,
                PolicyTypes.OBJECT, adminRole);
        String restrictedUserPolicy = createLinkedPolicy(dom419, "0003-legacy-user", "Regular Users (objects)",
                PolicyTypes.OBJECT, restrictedUserRole);
        grantRawEntry(dom419, derivedAdminPolicy, "settings/general-settings");
        grantRawEntry(dom419, restrictedUserPolicy, "browser/browser-data");

        // Offline 4.1.9 upgrade populates catalog, initializes preset agents while upgradeAdminPolicy is still empty,
        // then applies admin grants and records the baseline in the same transaction.
        builtins.reconcileCatalog();
        presetAgentInitializer.initializeDomain(dom419);
        grantRawEntry(dom419, upgradeAdminPolicy, RAIL_DEFAULTS);
        entryPolicies.recordCurrentBuiltinBaseline();

        // Preset agent EDIT lands in upgradeAdminPolicy (canonical name beats entry-bearing derivedAdminPolicy).
        var presetAgentIds = productStore.presetAgents(dom419, List.of("regular")).stream()
                .map(ProductStorageTypes.StoredRecord::id).toList();
        assertFalse(authStore.objectGrants(new ObjectTarget(dom419, Kind.AGENT, presetAgentIds.getFirst()),
                Verb.EDIT, Set.of(upgradeAdminPolicy)).isEmpty());
        assertTrue(authStore.objectGrants(new ObjectTarget(dom419, Kind.AGENT, presetAgentIds.getFirst()),
                Verb.EDIT, Set.of(derivedAdminPolicy)).isEmpty());

        // First 5.0 startup after 4.1.9 upgrade makes zero unexpected grants to the restricted 4.1.9 "user" role.
        builtins.reconcile();
        assertEquals(Set.of("browser/browser-data"), policyEntries(dom419, restrictedUserPolicy));
        assertFalse(hasEntry(dom419, upgradeAdminPolicy, SANDBOX_EGRESS));

        // Future version introducing sandbox-egress backfills it into upgradeAdminPolicy (not derivedAdminPolicy).
        jdbc.update("DELETE FROM builtin_entry_dependency_baseline WHERE entry_key = ? AND object_key = ?",
                ADMIN_BASELINE_KEY, SANDBOX_EGRESS);
        builtins.reconcile();
        assertTrue(hasEntry(dom419, upgradeAdminPolicy, SANDBOX_EGRESS));
        assertTrue(hasPanelUse(dom419, upgradeAdminPolicy, SANDBOX_EGRESS_PANEL));
        assertFalse(hasEntry(dom419, derivedAdminPolicy, SANDBOX_EGRESS));
    }

    private void insertDomain(String domainId) {
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, ?, '')", domainId, domainId);
        DomainMemberPolicy.create(domainId, roleDao, postSvc, rolePostDao);
    }

    private String createRole(String domainId, String name, int roleType) {
        var role = new SysRole();
        role.setDomainId(domainId);
        role.setRoleName(name);
        role.setRoleType(roleType);
        return roleDao.insert(role);
    }

    private String createLinkedPolicy(String domainId, String policyId, String name, int postType, String roleId) {
        var post = new SysPost();
        post.setId(policyId);
        post.setDomainId(domainId);
        post.setPostName(name);
        post.setPostType(postType);
        post.setFullData(0);
        post.setParentId("0");
        postSvc.createPresetPolicy(post);
        linkPolicy(roleId, policyId, postType);
        return policyId;
    }

    private void linkPolicy(String roleId, String policyId, int postType) {
        rolePostDao.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(postType).build());
    }

    private void grantRawEntry(String domainId, String policyId, String entryKey) {
        authStore.grantObject(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.ENTRY, entryKey), Verb.ENTER, null));
    }

    private void revokeEntryAndPanel(String domainId, String policyId, String entryKey, String panelId) {
        authStore.revokeObject(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.ENTRY, entryKey), Verb.ENTER, null));
        authStore.revokeObject(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.PANEL, panelId), Verb.USE, null));
    }

    private boolean hasEntry(String domainId, String policyId, String entryKey) {
        return !authStore.objectGrants(new ObjectTarget(domainId, Kind.ENTRY, entryKey), Verb.ENTER, Set.of(policyId)).isEmpty();
    }

    private boolean hasPanelUse(String domainId, String policyId, String panelId) {
        return !authStore.objectGrants(new ObjectTarget(domainId, Kind.PANEL, panelId), Verb.USE, Set.of(policyId)).isEmpty();
    }

    private Set<String> policyEntries(String domainId, String policyId) {
        return authStore.policyEntryGrants(domainId, policyId).stream()
                .map(grant -> grant.target().id())
                .collect(Collectors.toSet());
    }
}
