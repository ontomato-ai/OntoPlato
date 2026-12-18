package io.ontomato.dataengine.service.sys;

import io.ontomato.dataengine.applications.ApplicationAccess;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.SysPostDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRolePostRltDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysUserDaoJdbcImpl;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationController;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import io.ontomato.dataengine.applications.ApplicationIconCatalog;
import io.ontomato.dataengine.applications.ApplicationPanelReferences;
import io.ontomato.dataengine.productstorage.AuthorizationStoreTestWiring;
import io.ontomato.dataengine.productstorage.BuiltinProductCatalog;
import io.ontomato.dataengine.productstorage.PanelLookup;
import io.ontomato.dataengine.productstorage.PanelLookup.PanelFacts;
import io.ontomato.dataengine.service.BuiltinProductIds;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.controller.ModelSettingsController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.agent.OntologyAgentModelSettings;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.agent.RetrieverAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import io.ontomato.dataengine.service.authorization.PresetAgentRolePolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.sys.impl.UserSvcImpl;
import io.ontomato.dataengine.service.agent.KnowledgeGovernanceService;
import io.ontomato.dataengine.upgrade.ApplicationIdentityUpgrade;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.PlatformEvents;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

/** Uses only the explicitly supplied disposable PostgreSQL; never discovers a product database. */
class PlatformIdentityIntegrationTest {
    private final PostgresTestDatabase database = new PostgresTestDatabase();
    JdbcTemplate jdbc;
    TransactionTemplate transactions;
    ApplicationRegistry registry;
    PlatformEvents platformEvents;

    @AfterEach void cleanup() {
        database.close();
    }

    @BeforeEach void database() {
        jdbc = database.open();
        transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));
        registry = new ApplicationRegistry();
        platformEvents = new PlatformEvents(jdbc);
        jdbc.execute(AbsJdbcBaseDao.get(SysUser.class).ddl());
        jdbc.execute(AbsJdbcBaseDao.get(SysDomainMembership.class).ddl());
        jdbc.execute(AbsJdbcBaseDao.get(io.ontomato.dataengine.dao.sys.SysApiKey.class).ddl());
    }

    void upgrade() throws Exception {
        new io.ontomato.dataengine.applications.ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
        new ApplicationIdentityUpgrade(jdbc).afterPropertiesSet();
    }

    private DomainMemberPolicy setupEntryPolicies() {
        for (var type : List.of(SysDomain.class, SysRole.class, SysPost.class, SysRolePostRlt.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(type).ddl());
        }
        jdbc.update("INSERT INTO sys_domain(id) VALUES ('domain')");
        var postDao = new SysPostDaoJdbcImpl(jdbc);
        var rolePostDao = new SysRolePostRltDaoJdbcImpl(jdbc);
        var members = new DomainMemberPolicy(jdbc);
        var postSvc = new io.ontomato.dataengine.service.sys.impl.PostSvcImpl(postDao, null, rolePostDao, members);
        new AuthorizationSchemaUpgrade(jdbc, new SysRoleDaoJdbcImpl(jdbc), postSvc, rolePostDao).run();
        io.ontomato.dataengine.productstorage.GovernedProductStorageSchema.ensureTables(jdbc);
        platformEvents.initialize();
        return members;
    }

    private io.ontomato.dataengine.service.sys.PostSvc postSvc(DomainMemberPolicy members) {
        return new io.ontomato.dataengine.service.sys.impl.PostSvcImpl(
                new SysPostDaoJdbcImpl(jdbc), null, new SysRolePostRltDaoJdbcImpl(jdbc), members);
    }

    private final SaTokenIdentityService registrant = mock(SaTokenIdentityService.class);

    private JSONObject publish(ApplicationCatalog catalog, String id, ApplicationController.PanelRegistration registration,
            io.ontomato.dataengine.core.bean.User user, List<AuthorizationPolicies.EntryContentCandidates> candidates) {
        when(registrant.getCurrentUser()).thenReturn(user);
        RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(new MockHttpServletRequest()));
        try {
            var prepared = catalog.preparePanelSource(id, registration, user, false);
            var references = (ApplicationPanelReferences.References) prepared.get("references");
            return catalog.publishValidatedPanelSource(id, registration, user, false,
                new ApplicationPanelReferences.ValidatedReferences(references, candidates));
        } finally {
            RequestContextHolder.resetRequestAttributes();
        }
    }

    private static PanelLookup allPanelsPresent() {
        return (domainId, panelIds) -> {
            var result = new HashMap<String, PanelFacts>(panelIds.size());
            for (var id : panelIds) {
                if (id != null && !id.isBlank()) {
                    result.put(id, new PanelFacts(id, BuiltinProductIds.isReserved(id) ? null : domainId, null));
                }
            }
            return result;
        };
    }

    private ApplicationCatalog catalog(MemberPrincipalDirectory principals,
            JdbcAuthorizationStore store, AuthorizationService authorization) {
        var entryGrants = new AuthorizationPolicies(store, null, authorization, null, null);
        var access = new ApplicationAccess(mock(UserSvc.class), registry, store, entryGrants, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
        var catalog = new ApplicationCatalog(jdbc, transactions, access, "{}", mock(ApplicationIconCatalog.class), registrant,
            principals, authorization, allPanelsPresent());
        wireProductRegistry(store, catalog);
        return catalog;
    }

    private void wireProductRegistry(JdbcAuthorizationStore store, ApplicationCatalog catalog) {
        var json = new com.fasterxml.jackson.databind.ObjectMapper();
        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind.PANEL,
                        "builtin-product-browser", "Browser", null, List.of(), null),
                new BuiltinProductCatalog.Item(io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind.PANEL,
                        ApplicationCatalog.DEFAULT_FRAME_PANEL_ID, "Frame", null, List.of(), null))));
        AuthorizationStoreTestWiring.connectRegistry(store, jdbc, transactions, json, catalog, builtins);
    }

    @Test void builtinPanelUsesEntryPolicy() throws Exception {
        upgrade();
        var members = setupEntryPolicies();
        var store = new JdbcAuthorizationStore(jdbc, members);
        var viewer = new QueryAccessService.GrantUser("viewer", "domain");
        var identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenReturn(viewer);
        var principals = mock(MemberPrincipalDirectory.class);
        var subjects = mock(AuthorizationSubjects.class);
        var member = members.require("domain");
        when(subjects.resolveRoles("domain", "viewer"))
                .thenReturn(new io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution(Set.of(member.roleId()), Set.of(), List.of(), Set.of(), Map.of(), true));
        var catalog = catalog(principals, store, new AuthorizationService(subjects, store, null, null, null));

        var original = JSON.parseObject(new ClassPathResource("applications/browser.json").getContentAsString(StandardCharsets.UTF_8),
                ApplicationCatalog.Builtin.class);
        var use = new ApplicationPanelUse("objects", "objects", "builtin-product-browser", "/browser/data",
                null, Map.of("en", "Objects"), null, Map.of("selection", Collections.singletonMap("literal", null)),
                null, null, null, null, false);
        var named = new ApplicationPanelUse("browse", "browse", "builtin-product-browser", "/browser/list",
                null, Map.of("en", "Browse"), null, "browse");
        var metadata = original.declaration();
        var group = new ApplicationCatalog.Group("browse", Map.of("en", "Browse"), 0);
        var declaration = new ApplicationCatalog.Declaration(metadata.names(), metadata.descriptions(), metadata.icon(),
                List.of(group), List.of(use, named));
        catalog.builtins("data-engine", List.of(new ApplicationCatalog.Builtin(original.id(), original.kind(), original.rail(),
                original.category(), original.sort(), JSONObject.of("renderer", "panels", "path", "/browser"), null, declaration)));

        assertNoLegacyGrantTables();
        var http = MockMvcBuilders.standaloneSetup(new ApplicationController(catalog, identity,
                new WorkbenchServiceAuthentication("test-service"), null, transactions)).build();
        var deepLink = get("/platform/applications/resolve-entry").param("path", "/browser/data");
        http.perform(deepLink).andExpect(status().isForbidden());

        var root = new ObjectGrant(member.policyId(), new ObjectTarget("domain", Kind.ENTRY, "browser/objects"), Verb.ENTER, null);
        store.grantObject(root);
        store.grantObject(new ObjectGrant(member.policyId(), new ObjectTarget("domain", Kind.ENTRY, "browser/browse"), Verb.ENTER, null));
        http.perform(deepLink).andExpect(status().isForbidden());
        for (String panelId : List.of(ApplicationCatalog.DEFAULT_FRAME_PANEL_ID, use.panelId(), named.panelId())) {
            store.grantObject(new ObjectGrant(member.policyId(), new ObjectTarget("domain", Kind.PANEL, panelId), Verb.USE, null));
        }
        http.perform(deepLink).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.applicationId").value("browser"))
                .andExpect(jsonPath("$.data.use.id").value("objects"))
                .andExpect(jsonPath("$.data.use.names.en").value("Objects"))
                .andExpect(jsonPath("$.data.use.inMenu").value(false))
                .andExpect(jsonPath("$.data.use.inputs.selection.literal").hasJsonPath())
                .andExpect(jsonPath("$.data.menu.groups[0].key").value("browse"))
                .andExpect(jsonPath("$.data.menu.panelUses.length()").value(1))
                .andExpect(jsonPath("$.data.menu.panelUses[0].id").value("browse"));

        store.revokeObject(root);
        http.perform(deepLink).andExpect(status().isForbidden());
    }

    private void assertNoLegacyGrantTables() {
        assertFalse(jdbc.queryForObject("""
            SELECT to_regclass(format('%I.product_grant', current_schema())) IS NOT NULL
                OR to_regclass(format('%I.product_resource', current_schema())) IS NOT NULL
                OR to_regclass(format('%I.sys_menu', current_schema())) IS NOT NULL
                OR to_regclass(format('%I.sys_post_menu_rlt', current_schema())) IS NOT NULL
                OR to_regclass(format('%I.sys_post_api_rlt', current_schema())) IS NOT NULL
                OR to_regclass(format('%I.sys_api_permission', current_schema())) IS NOT NULL
            """, Boolean.class));
    }

    @Test void installedSystemAgentsUseRolePoliciesForSettingsAndPreserveRevocation() throws Exception {
        upgrade();
        var members = setupEntryPolicies();
        jdbc.update("INSERT INTO sys_role(id,role_type,domain_id) VALUES ('admin-role',1,'domain')");
        var store = new JdbcAuthorizationStore(jdbc, members);
        var rolePolicies = new PresetAgentRolePolicies(jdbc, store, postSvc(members),
                new SysRolePostRltDaoJdbcImpl(jdbc));
        var defaults = new PresetAgentPolicies(store, rolePolicies);
        var retriever = OntologyAgentStore.RETRIEVER;
        var target = new ObjectTarget("domain", Kind.AGENT, retriever);
        var webIds = List.of(UUID.randomUUID().toString(), UUID.randomUUID().toString());
        for (String id : java.util.stream.Stream.concat(java.util.stream.Stream.of(retriever), webIds.stream()).toList()) {
            jdbc.update("INSERT INTO governed_product_object (domain_id, kind, id, definition) VALUES ('domain', 'AGENT', ?, '{}'::jsonb)", id);
        }
        wireProductRegistry(store, mock(ApplicationCatalog.class));
        defaults.initialize("domain", List.of(retriever));
        defaults.initialize("domain", webIds);

        var memberRole = members.require("domain").roleId();
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles("domain", "admin")).thenReturn(
                new RoleResolution(Set.of("admin-role", memberRole), Set.of("admin-role"), List.of(), Set.of(), Map.of(), true));
        when(subjects.resolveRoles("domain", "member")).thenReturn(
                new RoleResolution(Set.of(memberRole), Set.of(), List.of(), Set.of(), Map.of(), false));
        var authorization = new AuthorizationService(subjects, store, null, null, null);
        var admin = new VerifiedIdentity("domain", "admin", CredentialLimit.UNRESTRICTED);
        var member = new VerifiedIdentity("domain", "member", CredentialLimit.UNRESTRICTED);
        var adminSubject = authorization.resolveSubject(admin);
        var memberSubject = authorization.resolveSubject(member);
        Set<Verb> management = Set.of(Verb.VIEW, Verb.EDIT);
        for (var range : authorization.readObjectRanges(adminSubject, Kind.AGENT, management).values()) {
            assertTrue(range.objectIds().containsAll(webIds));
            assertTrue(range.objectIds().contains(retriever));
        }
        for (var range : authorization.readObjectRanges(memberSubject, Kind.AGENT, management).values()) {
            assertTrue(Collections.disjoint(range.objectIds(), webIds));
            assertFalse(range.objectIds().contains(retriever));
        }
        var access = new RetrieverAccess(authorization);
        assertTrue(access.decide(memberSubject, Verb.USE).allowed());

        var managementAccess = mock(ManagementRequestAccess.class);
        var domainUser = mock(User.class);
        when(domainUser.getDomainId()).thenReturn("domain");
        when(managementAccess.require(anyString())).thenReturn(domainUser);
        var updated = JSONObject.of("modelSelection", JSONObject.of("modelId", "new-model"));
        var controller = new ModelSettingsController(null, null, new OntologyAgentModelSettings(jdbc, null), managementAccess);
        assertEquals(404, assertThrows(AgentHttpException.class,
                () -> controller.agent(retriever, updated)).status());

        var adminPolicy = store.policies("domain", Set.of("admin-role")).getFirst().policyId();
        store.replaceObjectLevel(adminPolicy, target, null);
        var restartedStore = new JdbcAuthorizationStore(jdbc, members);
        wireProductRegistry(restartedStore, mock(ApplicationCatalog.class));
        var restarted = new AuthorizationService(subjects, restartedStore, null, null, null);
        assertFalse(new RetrieverAccess(restarted).decide(restarted.resolveSubject(admin), Verb.VIEW).allowed());
        assertFalse(restarted.readObjectRanges(restarted.resolveSubject(admin), Kind.AGENT, Set.of(Verb.VIEW))
                .get(Verb.VIEW).objectIds().contains(retriever));
    }

    @Test void firstOpeningOnlyGrantsVerbsTheDefaultMemberPolicyAccepts() throws Exception {
        upgrade();
        var members = setupEntryPolicies();
        var store = new JdbcAuthorizationStore(jdbc, members);
        store.grantManagementOperation("domain", members.requireManagement("domain").policyId(), ObjectSave.APPLICATION);
        store.grantManagementOperation("domain", members.requireManagement("domain").policyId(), AuthorizationPolicies.CHANGE);
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles("domain", "author"))
                .thenReturn(new RoleResolution(Set.of(members.require("domain").roleId()), Set.of(), List.of(), Set.of(), Map.of(), false));
        var operations = new ManagementOperations(List.of(new ObjectSave(), () -> List.of(
                new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "Change policies", ManagementOperations.Access.CHANGE))));
        var authorization = new AuthorizationService(subjects, store, operations, null, null);
        var actions = mock(ActionDao.class);
        var action = new Action();
        action.setId("run-report");
        action.setDomainId("domain");
        action.setStatus(Action.STATUS_PUBLISHED);
        action.setCreatedBy("author");
        when(actions.queryById("run-report")).thenReturn(new Object[] { action });
        var admin = mock(AdminService.class);
        when(admin.getJSONRule("domain")).thenReturn(Map.of());
        var policies = new AuthorizationPolicies(store, operations, authorization, actions, admin);
        var access = new ApplicationAccess(mock(UserSvc.class), registry, store, policies, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
        var entryId = "app-policy-tree/home";
        var scope = new GrantScope(GrantScope.Kind.all, null, null);
        var candidates = List.of(
                new AuthorizationPolicies.EntryContentFact(Kind.AGENT, "helper", Verb.USE, null, "author", "Helper"),
                new AuthorizationPolicies.EntryContentFact(Kind.AGENT, "helper", Verb.VIEW, null, "author", "Helper definition"),
                new AuthorizationPolicies.EntryContentFact(Kind.ACTION, "run-report", Verb.EXECUTE, scope, null, "Run report"));
        var catalog = new ApplicationCatalog(jdbc, transactions, access, "{}", mock(ApplicationIconCatalog.class),
            registrant, new MemberPrincipalDirectory(jdbc), authorization, allPanelsPresent());
        wireProductRegistry(store, catalog);
        var use = new ApplicationPanelUse("home", "policy-tree-home", "builtin-product-browser",
                "/applications/app-policy-tree/home", null, Map.of("en", "Home"), null, null, null, null, null, null, false);
        var registration = new ApplicationController.PanelRegistration(
                new ApplicationController.PanelEntry("/applications/app-policy-tree", "panels"), List.of(use),
                new ApplicationCatalog.Declaration(Map.of("en", "Policy tree"), Map.of(), "calendar", List.of(), List.of()), List.of("home"));

        var result = publish(catalog, "app-policy-tree", registration, new QueryAccessService.GrantUser("author", "domain"),
            List.of(new AuthorizationPolicies.EntryContentCandidates(entryId, candidates)));
        assertEquals(new AuthorizationPolicies.EntryOpeningResult(List.of("Helper", "Run report"), List.of()), result.get("openingAccess"));
        var policyId = members.require("domain").policyId();
        assertEquals(Set.of(
                new ObjectGrant(policyId, new ObjectTarget("domain", Kind.ENTRY, entryId), Verb.ENTER, null),
                new ObjectGrant(policyId, new ObjectTarget("domain", Kind.AGENT, "helper"), Verb.USE, null),
                new ObjectGrant(policyId, new ObjectTarget("domain", Kind.ACTION, "run-report"), Verb.EXECUTE, scope)),
                Set.copyOf(store.policyObjectGrants("domain", policyId)));
    }

    @Test void firstRegistrationOpeningAndRetirementUseOrdinaryEntryPolicies() throws Exception {
        upgrade();
        var members = setupEntryPolicies();
        jdbc.update("INSERT INTO sys_role(id,role_type,domain_id) VALUES ('admin-role',1,'domain')");
        var store = new JdbcAuthorizationStore(jdbc, members);
        var author = new QueryAccessService.GrantUser("author", "domain");
        var identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenReturn(author);
        var principals = new MemberPrincipalDirectory(jdbc);
        store.grantManagementOperation("domain", members.requireManagement("domain").policyId(), ObjectSave.APPLICATION);
        store.grantManagementOperation("domain", members.requireManagement("domain").policyId(), AuthorizationPolicies.CHANGE);
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles(eq("domain"), anyString())).thenReturn(
            new RoleResolution(Set.of(members.require("domain").roleId()), Set.of(), List.of(), Set.of(), Map.of(), false));
        when(subjects.resolveRoles("domain", "admin")).thenReturn(
            new io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true));
        var operations = new ManagementOperations(List.of(new ObjectSave(), () -> List.of(
                new ManagementOperations.Operation(AuthorizationPolicies.READ, "Read policies", ManagementOperations.Access.READ),
                new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "Change policies", ManagementOperations.Access.CHANGE))));
        var catalog = catalog(principals, store, new AuthorizationService(subjects, store, operations, null, null));
        var declaration = new ApplicationCatalog.Declaration(Map.of("en", "Example"), Map.of(), "calendar",
                List.of(), List.of());
        var entry = new ApplicationController.PanelEntry("/applications/app-example", "panels");
        var first = new ApplicationPanelUse("first", "first", "builtin-product-browser",
                "/applications/app-example/first", null, Map.of("en", "First"), null, null, null, null, null, null, false);
        var second = new ApplicationPanelUse("second", "second", "builtin-product-browser",
                "/applications/app-example/second", null, Map.of("en", "Second"), null, null, null, null, null, null, false);
        var body = new ApplicationController.PanelRegistration(entry, List.of(first, second), declaration, List.of("first"));
        var policyId = members.require("domain").policyId();
        var initiallyOpen = new ObjectTarget("domain", Kind.ENTRY, "app-example/first");
        var restricted = new ObjectTarget("domain", Kind.ENTRY, "app-example/second");
        var initialGrant = new ObjectGrant(policyId, initiallyOpen, Verb.ENTER, null);
        publish(catalog, "app-example", body, author, List.of());

        assertTrue(catalog.catalogueRecord("app-example", author).getBooleanValue("canMaintain"));
        assertThrows(ResponseStatusException.class,
            () -> catalog.managePanelUses("app-example", new QueryAccessService.GrantUser("admin", "domain")));
        assertNoLegacyGrantTables();
        assertEquals(Set.of(policyId), entryPolicyIds(store, initiallyOpen));
        assertTrue(entryPolicyIds(store, restricted).isEmpty());

        store.revokeObject(initialGrant);
        publish(catalog, "app-example", body, author, List.of());
        assertTrue(entryPolicyIds(store, initiallyOpen).isEmpty());

        var http = MockMvcBuilders.standaloneSetup(new ApplicationController(catalog, identity,
                new WorkbenchServiceAuthentication("test-service"), null, transactions)).build();

        store.grantObject(new ObjectGrant(policyId, restricted, Verb.ENTER, null));
        assertEquals(Set.of(policyId), entryPolicyIds(store, restricted));
        publish(catalog, "app-example", new ApplicationController.PanelRegistration(entry, List.of(first), declaration, null), author, List.of());
        assertTrue(entryPolicyIds(store, restricted).isEmpty());

        store.grantObject(initialGrant);
        http.perform(delete("/platform/applications/app-example")).andExpect(status().isNoContent());
        assertTrue(entryPolicyIds(store, initiallyOpen).isEmpty());
        assertNoLegacyGrantTables();

        var closed = new ApplicationController.PanelRegistration(entry, List.of(first, second), declaration, List.of());
        publish(catalog, "app-example", closed, new QueryAccessService.GrantUser("new-author", "domain"), List.of());
        assertTrue(catalog.catalogueRecord("app-example", new QueryAccessService.GrantUser("new-author", "domain"))
            .getBooleanValue("canMaintain"));
        assertThrows(ResponseStatusException.class, () -> catalog.managePanelUses("app-example", author));
        assertNoLegacyGrantTables();
        assertTrue(entryPolicyIds(store, initiallyOpen).isEmpty());
        assertTrue(entryPolicyIds(store, restricted).isEmpty());
    }

    private static Set<String> entryPolicyIds(JdbcAuthorizationStore store, ObjectTarget target) {
        return store.namedObjectGrants(target).stream()
                .filter(grant -> grant.verb() == Verb.ENTER)
                .map(NamedObjectGrant::policyId)
                .collect(java.util.stream.Collectors.toSet());
    }

    @SuppressWarnings("unchecked")
    UserSvcImpl users(PlatformEvents eventWriter) {
        var members = mock(SysDomainMembershipDao.class);
        when(members.queryList(any(CSysDomainMembership.class))).thenReturn(List.of());
        var governance = mock(org.springframework.beans.factory.ObjectProvider.class);
        when(governance.getObject()).thenReturn(mock(KnowledgeGovernanceService.class));
        return new UserSvcImpl(new SysUserDaoJdbcImpl(jdbc), null, null, null, null, members, new io.ontomato.dataengine.dao.sys.impl.SysApiKeyDaoJdbcImpl(jdbc), transactions, jdbc,
                eventWriter, governance, org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), io.ontomato.dataengine.test.NoDerivedAttributes.sources());
    }
    void account(String id) {
        var user = new SysUser(); user.setId(id); user.setLoginCode(id); user.setActive(1); user.setEnable(1);
        new SysUserDaoJdbcImpl(jdbc).insert(user);
    }

    @Test void eventWriteFailureRollsBackAccountAndSuccessfulDeletionPersistsForOfflineConsumer() throws Exception {
        upgrade(); platformEvents.initialize(); account("alice");
        var failing = spy(platformEvents);
        doAnswer(call -> { call.callRealMethod(); throw new IllegalStateException("event failure"); }).when(failing).appendAccountDeleted(any());
        io.ontomato.dataengine.test.EmptyLockTables.createPersonalTables(jdbc);
        assertThrows(IllegalStateException.class, () -> users(failing).deleteGlobalAccounts(Set.of("alice")));
        assertNotNull(new SysUserDaoJdbcImpl(jdbc).getById("alice"));
        assertTrue(platformEvents.read(0, 100).events().isEmpty());
        users(platformEvents).deleteGlobalAccounts(Set.of("alice"));
        var page = platformEvents.read(0, 100);
        assertEquals("alice", ((PlatformEvents.AccountDeleted) page.events().getFirst()).userId());
        assertEquals(page, new PlatformEvents(jdbc).read(0, 100));
        assertEquals(page.nextCursor(), platformEvents.read(Long.parseLong(page.nextCursor()), 100).nextCursor());
        assertThrows(ResponseStatusException.class, () -> platformEvents.read(-1, 100));
    }

    @Test void laterTransactionCannotCommitAheadOfEarlierEvent() throws Exception {
        upgrade(); platformEvents.initialize();
        var inserted = new CountDownLatch(1); var release = new CountDownLatch(1); var secondStarted = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> transactions.executeWithoutResult(status -> {
                platformEvents.lockStream(); platformEvents.appendAccountDeleted(List.of("first")); inserted.countDown();
                try { assertTrue(release.await(10, TimeUnit.SECONDS)); } catch (InterruptedException e) { throw new RuntimeException(e); }
            }));
            assertTrue(inserted.await(10, TimeUnit.SECONDS));
            var second = executor.submit(() -> transactions.executeWithoutResult(status -> {
                secondStarted.countDown(); platformEvents.lockStream(); platformEvents.appendAccountDeleted(List.of("second"));
            }));
            try {
                assertTrue(secondStarted.await(10, TimeUnit.SECONDS));
                assertThrows(TimeoutException.class, () -> second.get(150, TimeUnit.MILLISECONDS));
                assertTrue(platformEvents.read(0, 100).events().isEmpty());
            } finally { release.countDown(); }
            first.get(10, TimeUnit.SECONDS); second.get(10, TimeUnit.SECONDS);
        }
        var firstPage = platformEvents.read(0, 1);
        assertTrue(firstPage.hasMore());
        assertEquals("first", ((PlatformEvents.AccountDeleted) firstPage.events().getFirst()).userId());
        assertEquals("second", ((PlatformEvents.AccountDeleted) platformEvents.read(Long.parseLong(firstPage.nextCursor()), 1).events().getFirst()).userId());
    }
}
