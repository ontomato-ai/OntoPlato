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
import io.ontomato.dataengine.service.authorization.EntryDependencyChanges;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.SysPostDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRolePostRltDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysUserDaoJdbcImpl;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationController;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import io.ontomato.dataengine.applications.PanelResources;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.controller.ModelSettingsController;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.agent.OntologyAgentModelSettings;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.agent.RetrieverAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import io.ontomato.dataengine.service.authorization.PresetAgentRolePolicies;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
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
        registry = new ApplicationRegistry(jdbc);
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
        platformEvents.initialize();
        return members;
    }

    private io.ontomato.dataengine.service.sys.PostSvc postSvc(DomainMemberPolicy members) {
        return new io.ontomato.dataengine.service.sys.impl.PostSvcImpl(
                new SysPostDaoJdbcImpl(jdbc), null, new SysRolePostRltDaoJdbcImpl(jdbc), members);
    }

    private ApplicationCatalog catalog(MemberPrincipalDirectory principals, ApplicationEntryPolicies policies,
            JdbcAuthorizationStore store, AuthorizationService authorization) {
        var entryGrants = new AuthorizationPolicies(store, null, authorization, null, null, null, null, null);
        var access = new ApplicationAccess(mock(UserSvc.class), registry, policies, store, entryGrants);
        return new ApplicationCatalog(jdbc, transactions, access, "{}", mock(PanelResources.class), principals, authorization);
    }

    @Test void builtinPanelUsesEntryPolicy() throws Exception {
        upgrade();
        var members = setupEntryPolicies();
        var store = new JdbcAuthorizationStore(jdbc, members);
        var policies = new ApplicationEntryPolicies(members, store, postSvc(members),
                new SysRolePostRltDaoJdbcImpl(jdbc));
        var viewer = new QueryAccessService.GrantUser("viewer", "domain");
        var identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenReturn(viewer);
        var principals = mock(MemberPrincipalDirectory.class);
        var subjects = mock(AuthorizationSubjects.class);
        var member = members.require("domain");
        when(subjects.resolveRoles("domain", "viewer"))
                .thenReturn(new io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution(Set.of(member.roleId()), Set.of(), List.of(), Set.of(), Map.of(), true));
        var catalog = catalog(principals, policies, store, new AuthorizationService(subjects, store, null, null, null));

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
                new WorkbenchServiceAuthentication("test-service"))).build();
        var deepLink = get("/platform/applications/resolve-entry").param("path", "/browser/data");
        http.perform(deepLink).andExpect(status().isForbidden());

        var root = new ObjectGrant(member.policyId(), new ObjectTarget("domain", Kind.ENTRY, "browser/objects"), Verb.ENTER, null);
        store.grantObject(root);
        store.grantObject(new ObjectGrant(member.policyId(), new ObjectTarget("domain", Kind.ENTRY, "browser/browse"), Verb.ENTER, null));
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
        var members = setupEntryPolicies();
        jdbc.update("INSERT INTO sys_role(id,role_type,domain_id) VALUES ('admin-role',1,'domain')");
        var store = new JdbcAuthorizationStore(jdbc, members);
        var rolePolicies = new PresetAgentRolePolicies(jdbc, store, postSvc(members),
                new SysRolePostRltDaoJdbcImpl(jdbc));
        var defaults = new PresetAgentPolicies(store, rolePolicies);
        var retriever = OntologyAgentStore.RETRIEVER;
        var target = new ObjectTarget("domain", Kind.AGENT, retriever);
        var webIds = List.of(UUID.randomUUID().toString(), UUID.randomUUID().toString());
        defaults.initialize("domain", List.of(retriever), false);
        defaults.initialize("domain", webIds, true);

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

        var callers = mock(OntologyAgentAccess.class);
        when(callers.authenticated(any())).thenReturn(new OntologyAgentAccess.Context(
                new OntologyAgentStore.Owner("admin", "domain"), null, null, null, "en", null, null));
        var models = mock(OntologyAgentModelSettings.class);
        var updated = JSONObject.of("modelSelection", JSONObject.of("modelId", "new-model"));
        when(models.save(eq("domain"), eq(retriever), any())).thenReturn(updated);
        var controller = new ModelSettingsController(null, callers, models, access, null);
        controller.agent(retriever, updated, new MockHttpServletRequest());
        verify(models).save("domain", retriever, updated);

        var adminPolicy = store.policies("domain", Set.of("admin-role")).getFirst().policyId();
        store.revokeObject(new ObjectGrant(adminPolicy, target, Verb.VIEW, null));
        var restarted = new AuthorizationService(subjects, new JdbcAuthorizationStore(jdbc, members), null, null, null);
        assertFalse(new RetrieverAccess(restarted).decide(restarted.resolveSubject(admin), Verb.VIEW).allowed());
        assertFalse(restarted.readObjectRanges(restarted.resolveSubject(admin), Kind.AGENT, Set.of(Verb.VIEW))
                .get(Verb.VIEW).objectIds().contains(retriever));
    }

    @Test void firstOpeningOnlyGrantsVerbsTheDefaultMemberPolicyAccepts() throws Exception {
        upgrade();
        var members = setupEntryPolicies();
        var store = new JdbcAuthorizationStore(jdbc, members);
        var entryPolicies = new ApplicationEntryPolicies(members, store, postSvc(members),
                new SysRolePostRltDaoJdbcImpl(jdbc));
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles("domain", "author"))
                .thenReturn(new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false));
        var operations = new ManagementOperations(List.of(() -> List.of(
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
        var policies = new AuthorizationPolicies(store, operations, authorization, actions, admin, null, null, null);
        var access = new ApplicationAccess(mock(UserSvc.class), registry, entryPolicies, store, policies);
        var panels = mock(PanelResources.class);
        var entryId = "app-policy-tree/home";
        var scope = new GrantScope(GrantScope.Kind.all, null, null);
        var candidates = List.of(
                new AuthorizationPolicies.EntryContentFact(Kind.AGENT, "helper", Verb.USE, false, null, "author", "Helper"),
                new AuthorizationPolicies.EntryContentFact(Kind.AGENT, "helper", Verb.VIEW, false, null, "author", "Helper definition"),
                new AuthorizationPolicies.EntryContentFact(Kind.ACTION, "run-report", Verb.EXECUTE, false, scope, null, "Run report"),
                new AuthorizationPolicies.EntryContentFact(Kind.ACTION, "run-report", Verb.VIEW, false, null, null, "Action definition"),
                new AuthorizationPolicies.EntryContentFact(Kind.READ_FUNCTION, "read-report", Verb.VIEW, false, null, null, "Read function definition"));
        when(panels.requireUsableRegistration(eq("domain"), eq("app-policy-tree"), any(), anyList(), any(), any(), any(), any(), anyList()))
                .thenReturn(List.of(new AuthorizationPolicies.EntryContentCandidates(entryId, candidates)));
        var catalog = new ApplicationCatalog(jdbc, transactions, access, "{}", panels, new MemberPrincipalDirectory(jdbc), authorization);
        var use = new ApplicationPanelUse("home", "policy-tree-home", "builtin-product-browser",
                "/applications/app-policy-tree/home", null, Map.of("en", "Home"), null, null, null, null, null, null, false);
        var registration = new ApplicationController.PanelRegistration(
                new ApplicationController.PanelEntry("/applications/app-policy-tree", "panels"), List.of(use),
                new ApplicationCatalog.Declaration(Map.of("en", "Policy tree"), Map.of(), "calendar", List.of(), List.of()), List.of("home"));

        var result = catalog.putPanelUses("app-policy-tree", registration, new QueryAccessService.GrantUser("author", "domain"));
        assertEquals(new AuthorizationPolicies.EntryOpeningResult(List.of("Helper", "Run report"), List.of()), result.get("openingAccess"));
        var policyId = members.require("domain").policyId();
        assertEquals(Set.of(
                new ObjectGrant(policyId, new ObjectTarget("domain", Kind.ENTRY, entryId), Verb.ENTER, null),
                new ObjectGrant(policyId, new ObjectTarget("domain", Kind.AGENT, "helper"), Verb.USE, null),
                new ObjectGrant(policyId, new ObjectTarget("domain", Kind.ACTION, "run-report"), Verb.EXECUTE, scope)),
                Set.copyOf(store.policyObjectGrants("domain", policyId)));

        var changes = new EntryDependencyChanges(store, catalog, transactions, jdbc);
        changes.run();
        String sequence = jdbc.queryForObject("""
                SELECT sequence FROM sys_platform_event WHERE payload ->> 'entryId' = ?
                """, String.class, entryId);
        changes.apply(new EntryDependencyChanges.Publication("domain",
                new EntryDependencyChanges.Source("application", sequence, "author"),
                List.of(new EntryDependencyChanges.EntryChange(entryId, List.of(), candidates.stream()
                        .map(item -> new EntryDependencyChanges.Dependency(item.kind(), item.id(), item.verb(), null)).toList()))));
        assertTrue(store.pendingGrants("domain", policyId).isEmpty());
    }

    @Test void firstRegistrationOpeningAndRetirementUseOrdinaryEntryPolicies() throws Exception {
        upgrade();
        var members = setupEntryPolicies();
        jdbc.update("INSERT INTO sys_role(id,role_type,domain_id) VALUES ('admin-role',1,'domain')");
        var store = new JdbcAuthorizationStore(jdbc, members);
        var policies = new ApplicationEntryPolicies(members, store, postSvc(members),
                new SysRolePostRltDaoJdbcImpl(jdbc));
        var author = new QueryAccessService.GrantUser("author", "domain");
        var identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenReturn(author);
        var principals = new MemberPrincipalDirectory(jdbc);
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles(eq("domain"), anyString())).thenReturn(
            new io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false));
        when(subjects.resolveRoles("domain", "admin")).thenReturn(
            new io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true));
        var operations = new ManagementOperations(List.of(() -> List.of(
                new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "Change policies", ManagementOperations.Access.CHANGE))));
        var catalog = catalog(principals, policies, store, new AuthorizationService(subjects, store, operations, null, null));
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
        catalog.putPanelUses("app-example", body, author);

        assertTrue(catalog.catalogueRecord("app-example", author).getBooleanValue("canMaintain"));
        assertThrows(ResponseStatusException.class,
            () -> catalog.managePanelUses("app-example", new QueryAccessService.GrantUser("admin", "domain")));
        assertNoLegacyGrantTables();
        assertEquals(Set.of(policyId), store.entryPolicies(initiallyOpen));
        assertTrue(store.entryPolicies(restricted).isEmpty());

        store.revokeObject(initialGrant);
        catalog.putPanelUses("app-example", body, author);
        assertTrue(store.entryPolicies(initiallyOpen).isEmpty());

        var http = MockMvcBuilders.standaloneSetup(new ApplicationController(catalog, identity,
                new WorkbenchServiceAuthentication("test-service"))).build();
        var opening = "/platform/applications/app-example/entries/second/domain-opening";
        http.perform(put("/platform/applications/app-example/entries/missing/domain-opening")
                .contentType("application/json").content("{\"open\":true}")).andExpect(status().isNotFound());
        when(identity.getCurrentUser()).thenReturn(new QueryAccessService.GrantUser("outsider", "domain"));
        http.perform(put(opening).contentType("application/json").content("{\"open\":true}")).andExpect(status().isForbidden());
        assertTrue(store.pendingGrants("domain", policyId).isEmpty());
        when(identity.getCurrentUser()).thenReturn(author);

        for (int attempt = 0; attempt < 2; attempt++) {
            http.perform(put(opening).contentType("application/json").content("{\"open\":true}")).andExpect(status().isNoContent());
        }
        var pending = store.pendingGrants("domain", policyId);
        assertEquals(1, pending.size());
        assertEquals(restricted, pending.getFirst().entry());
        assertEquals(restricted, pending.getFirst().grant().target());
        assertTrue(store.entryPolicies(restricted).isEmpty());
        http.perform(put(opening).contentType("application/json").content("{\"open\":false}")).andExpect(status().isNoContent());
        assertTrue(store.pendingGrants("domain", policyId).isEmpty());

        http.perform(put(opening).contentType("application/json").content("{\"open\":true}")).andExpect(status().isNoContent());
        store.resolvePendingGrant("domain", policyId, store.pendingGrants("domain", policyId).getFirst().id(), true, null);
        http.perform(put(opening).contentType("application/json").content("{\"open\":true}")).andExpect(status().isNoContent());
        http.perform(put(opening).contentType("application/json").content("{\"open\":false}")).andExpect(status().isNoContent());
        assertTrue(store.pendingGrants("domain", policyId).isEmpty());
        assertEquals(Set.of(policyId), store.entryPolicies(restricted));

        store.addPendingGrant(new PendingGrant(0, "panel-change", "change", "author", restricted,
                new ObjectGrant(policyId, new ObjectTarget("domain", Kind.PANEL, "new-panel"), Verb.USE, null)));
        catalog.putPanelUses("app-example", new ApplicationController.PanelRegistration(entry, List.of(first), declaration, null), author);
        assertTrue(store.entryPolicies(restricted).isEmpty());
        assertTrue(store.pendingGrants("domain", policyId).isEmpty());

        store.grantObject(initialGrant);
        http.perform(delete("/platform/applications/app-example")).andExpect(status().isNoContent());
        assertTrue(store.entryPolicies(initiallyOpen).isEmpty());
        assertNoLegacyGrantTables();

        var closed = new ApplicationController.PanelRegistration(entry, List.of(first, second), declaration, List.of());
        catalog.putPanelUses("app-example", closed, new QueryAccessService.GrantUser("new-author", "domain"));
        assertTrue(catalog.catalogueRecord("app-example", new QueryAccessService.GrantUser("new-author", "domain"))
            .getBooleanValue("canMaintain"));
        assertThrows(ResponseStatusException.class, () -> catalog.managePanelUses("app-example", author));
        assertNoLegacyGrantTables();
        assertTrue(store.entryPolicies(initiallyOpen).isEmpty());
        assertTrue(store.entryPolicies(restricted).isEmpty());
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
