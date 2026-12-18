package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.controller.ObjectAuthorizationController.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.controller.ObjectAuthorizationController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class ObjectAuthorizationControllerTest {
    private static final String TARGET = """
            {"domainId":"domain","kind":"AGENT","id":"agent"}
            """;
    private static final String AUTHOR = """
            {"ownerId":"user","state":"DRAFT"}
            """;
    private static final String OTHER = """
            {"ownerId":"other","state":"PUBLISHED"}
            """;
    private static final ObjectTarget AGENT = new ObjectTarget("domain", Kind.AGENT, "agent");

    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final JdbcAuthorizationStore store = mock(JdbcAuthorizationStore.class);
    private final MemberPrincipalDirectory principals = mock(MemberPrincipalDirectory.class);
    private final User user = mock(User.class);
    private ObjectPermissionService objectPermissions;
    private MockMvc http;

    @BeforeEach
    void setUp() {
        var operations = new ManagementOperations(List.of(new io.ontomato.dataengine.service.authorization.ObjectSave(), new AuthorizationPolicies.Operations()));
        var authorization = new AuthorizationService(subjects, store, operations,
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
        var policies = new AuthorizationPolicies(store, operations, authorization, null, null);
        objectPermissions = new ObjectPermissionService(authorization, policies, store, subjects, principals,
                null, null, null, null, null, null);
        http = MockMvcBuilders.standaloneSetup(new ObjectAuthorizationController(
                new WorkbenchServiceAuthentication("workbench"), identity, authorization, policies, objectPermissions, null))
                .setControllerAdvice(new BaseControllerAdvice()).build();
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn("user");
        when(user.isEnable()).thenReturn(true);
        when(user.getId()).thenReturn("user");
        when(user.getDomainId()).thenReturn("domain");
        roles(false);
    }

    @Test
    void requiresWorkbenchAndOrdinaryActiveUser() throws Exception {
        http.perform(post(DECIDE_BATCH).contentType(MediaType.APPLICATION_JSON).content("{\"requests\":[]}"))
                .andExpect(status().isForbidden());
        http.perform(rpc(DECIDE_BATCH, "{\"requests\":[]}").requestAttr(QueryGrantService.ATTRIBUTE, Map.of("userId", "user")))
                .andExpect(status().isUnauthorized());
        when(user.isEnable()).thenReturn(false);
        http.perform(rpc(DECIDE_BATCH, "{\"requests\":[]}")).andExpect(status().isUnauthorized());
        when(identity.getCurrentUser()).thenReturn(null);
        http.perform(rpc(FIRST_PUBLICATION, publication(AUTHOR, "{\"kind\":\"domain\"}")))
                .andExpect(status().isUnauthorized());
        verifyNoInteractions(subjects, store);
    }

    @Test
    void collectionRangesUseTheSameWorkbenchAndUserBoundary() throws Exception {
        var input = """
                {"kind":"PANEL","verbs":["VIEW","EDIT"]}
                """;
        http.perform(post(READ_RANGES).contentType(MediaType.APPLICATION_JSON).content(input))
                .andExpect(status().isForbidden());
        http.perform(rpc(READ_RANGES, input).requestAttr(QueryGrantService.ATTRIBUTE, Map.of("userId", "user")))
                .andExpect(status().isUnauthorized());
        http.perform(rpc(READ_RANGES, "{\"kind\":\"PROJECTION\",\"verbs\":[\"EXECUTE\"]}")).andExpect(status().isBadRequest());
        http.perform(rpc(READ_RANGES, input.replace("PANEL", "METRIC"))).andExpect(status().isBadRequest());
        verifyNoInteractions(subjects, store);

        when(store.publishedObjectFacts("domain", Kind.PANEL)).thenReturn(Map.of(
                "editable", new OwnerFacts("someone", DefinitionState.PUBLISHED)));
        when(store.objectKeysByVerb("domain", Kind.PANEL, Set.of(Verb.USE, Verb.EDIT), Set.of()))
                .thenReturn(Map.of(Verb.EDIT, Set.of("editable")));
        http.perform(rpc(READ_RANGES, input)).andExpect(status().isOk())
                .andExpect(jsonPath("$.ranges.VIEW.objectIds[0]").value("editable"))
                .andExpect(jsonPath("$.ranges.VIEW.all").value(false))
                .andExpect(jsonPath("$.ranges.EDIT.objectIds[0]").value("editable"));
        verify(subjects).resolveRoles("domain", "user");
        verify(store).objectKeysByVerb("domain", Kind.PANEL, Set.of(Verb.USE, Verb.EDIT), Set.of());
        verify(store, never()).objectGrants(any(), any(), any());
    }

    @Test
    void resolvesOnceAndIgnoresClaimedUserId() throws Exception {
        objectPolicy();
        when(store.managementOperations("domain", Set.of("test-save-policy"))).thenReturn(Set.of("agents.save"));
        http.perform(rpc(DECIDE_BATCH, """
                {"userId":"other","requests":[{"target":%s,"verb":"VIEW","ownerFacts":%s},
                 {"save":"AGENT"},{"target":%s,"verb":"EDIT","ownerFacts":%s}]}
                """.formatted(TARGET, OTHER, TARGET, AUTHOR)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.decisions[0].code").value("OBJECT_FORBIDDEN"))
                .andExpect(jsonPath("$.decisions[0].params.objectKind").value("AGENT"))
                .andExpect(jsonPath("$.decisions[0].params.verb").value("VIEW"))
                .andExpect(jsonPath("$.decisions[1].allowed").value(true))
                .andExpect(jsonPath("$.decisions[1].params").isEmpty())
                .andExpect(jsonPath("$.decisions[2].allowed").value(true));
        verify(subjects).resolveRoles("domain", "user");
    }

    @Test
    void rejectsCrossDomainAndMalformedFactsBeforeResolvingPermissions() throws Exception {
        http.perform(rpc(DECIDE_BATCH, """
                {"requests":[{"save":"AGENT"},{"target":%s,"verb":"VIEW","ownerFacts":%s}]}
                """.formatted(TARGET.replace(":\"domain\"", ":\"foreign\""), OTHER))).andExpect(status().isForbidden());
        http.perform(rpc(DECIDE_BATCH, """
                {"requests":[{"target":%s,"verb":"VIEW","ownerFacts":{"ownerId":"user"}}]}
                """.formatted(TARGET))).andExpect(status().isBadRequest());
        http.perform(rpc(DECIDE_BATCH, """
                {"requests":[{"save":"AGENT","target":%s}]}
                """.formatted(TARGET))).andExpect(status().isBadRequest());
        verifyNoInteractions(subjects, store);
    }

    @Test
    void firstPublicationGrantsDomainUseAndRejectsReplayOrNonEditor() throws Exception {
        when(store.domainPolicy("domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
        var access = "{\"kind\":\"domain\"}";
        http.perform(rpc(FIRST_PUBLICATION, publication(AUTHOR, access))).andExpect(status().isOk())
                .andExpect(jsonPath("$.granted").value(true));
        http.perform(rpc(FIRST_PUBLICATION, publication(AUTHOR.replace("DRAFT", "PUBLISHED"), access)))
                .andExpect(status().isBadRequest());
        http.perform(rpc(FIRST_PUBLICATION, publication(AUTHOR.replace("\"user\"", "\"other\""), access)))
                .andExpect(status().isForbidden());
        verify(store).grantObject(new ObjectGrant("default", AGENT, Verb.USE, null));
    }

    @Test
    void explicitPolicyPublicationRefusesNonManagerAndGrantsForManager() throws Exception {
        when(store.objectPolicyCandidates("domain")).thenReturn(List.of(
                new AuthorizationPolicies.ObjectPolicyCandidate("chosen", "Operators")));
        var access = "{\"kind\":\"policy\",\"policyId\":\"chosen\"}";
        var grant = new ObjectGrant("chosen", AGENT, Verb.USE, null);

        http.perform(rpc(FIRST_PUBLICATION_OPTIONS, "{}")).andExpect(status().isOk())
                .andExpect(jsonPath("$.defaultKind").value("self"))
                .andExpect(jsonPath("$.canSelectPolicy").value(false))
                .andExpect(jsonPath("$.options.length()").value(2));
        http.perform(rpc(FIRST_PUBLICATION, publication(AUTHOR, "{\"kind\":\"self\"}"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.granted").value(false));
        http.perform(rpc(FIRST_PUBLICATION, publication(AUTHOR, access))).andExpect(status().isForbidden());
        verify(store, never()).grantObject(any());

        roles(true);
        http.perform(rpc(FIRST_PUBLICATION_OPTIONS, "{}")).andExpect(status().isOk())
                .andExpect(jsonPath("$.canSelectPolicy").value(true))
                .andExpect(jsonPath("$.options.length()").value(3))
                .andExpect(jsonPath("$.policies[0].id").value("chosen"));
        http.perform(rpc(FIRST_PUBLICATION, publication(AUTHOR, access))).andExpect(status().isOk())
                .andExpect(jsonPath("$.granted").value(true));
        verify(store).grantObject(grant);
    }

    @Test
    void unifiedObjectPermissionEndpointsEnforceManageAndReadGates() throws Exception {
        when(store.effectiveVerb(any(), any())).thenCallRealMethod();
        when(store.registeredTarget(any())).thenReturn(true);
        when(store.domainPolicy("domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
        when(store.activeDomainMemberCount("domain")).thenReturn(5);
        when(principals.principalNames(eq("domain"), anyList())).thenReturn(Map.of("user", "Alice"));

        when(store.registeredTarget(AGENT)).thenReturn(true);
        var set = """
                {"kind":"AGENT","id":"agent","action":"setPolicyGrant","policyId":"chosen","level":"VIEW","ownerFacts":%s}
                """.formatted(AUTHOR);
        http.perform(rpc(CHANGE, set)).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("MANAGEMENT_FORBIDDEN"))
                .andExpect(jsonPath("$.params.operation").value(AuthorizationPolicies.CHANGE))
                .andExpect(jsonPath("$.params.objectKind").doesNotExist());
        roles(true);
        // Workbench-owned kinds require owner facts and built-in panels cannot be granted EDIT.
        http.perform(rpc(CHANGE, """
                {"kind":"AGENT","id":"agent","action":"setPolicyGrant","policyId":"chosen","level":"VIEW"}
                """)).andExpect(status().isBadRequest());
        http.perform(rpc(CHANGE, """
                {"kind":"PANEL","id":"builtin-product-frame","action":"setPolicyGrant","policyId":"chosen","level":"EDIT","ownerFacts":%s}
                """.formatted(AUTHOR))).andExpect(status().isBadRequest());
        http.perform(rpc(CHANGE, set)).andExpect(status().isOk())
                .andExpect(jsonPath("$.policyId").value("chosen"))
                .andExpect(jsonPath("$.changed").value(true));
        verify(store).replaceObjectLevel("chosen", AGENT, Verb.VIEW);

        var remove = """
                {"kind":"AGENT","id":"agent","action":"removePolicyGrant","policyId":"chosen","ownerFacts":%s}
                """.formatted(AUTHOR);
        http.perform(rpc(CHANGE, remove)).andExpect(status().isOk());
        verify(store).replaceObjectLevel("chosen", AGENT, null);

        var closeDomain = """
                {"kind":"AGENT","id":"agent","action":"setDomainWide","enabled":false,"ownerFacts":%s}
                """.formatted(AUTHOR);
        http.perform(rpc(CHANGE, closeDomain)).andExpect(status().isOk());
        verify(store).replaceObjectLevel("default", AGENT, null);

        when(store.namedObjectGrants(AGENT)).thenReturn(List.of(
                new NamedObjectGrant("default", "Members", AGENT, Verb.USE, null),
                new NamedObjectGrant("chosen", "Operators", AGENT, Verb.VIEW, null)));
        when(store.objectPolicyCandidates("domain")).thenReturn(List.of(
                new AuthorizationPolicies.ObjectPolicyCandidate("chosen", "Operators"),
                new AuthorizationPolicies.ObjectPolicyCandidate("analysts", "Analysts")));
        when(store.policyRoles(eq("domain"), anySet())).thenReturn(Map.of(
                "chosen", List.of(new JdbcAuthorizationStore.RoleName("r1", "Ops")),
                "analysts", List.of()));
        when(store.directRoleUserIds("domain", Set.of("r1"))).thenReturn(Map.of("r1", Set.of("u1", "u2")));
        when(subjects.organizationRoleUsers("domain", Set.of("r1"))).thenReturn(Map.of("r1", Set.of("u2", "u3")));

        http.perform(rpc(DETAIL, """
                {"kind":"AGENT","id":"agent","name":"Sales Agent","ownerFacts":%s}
                """.formatted(AUTHOR))).andExpect(status().isOk())
                .andExpect(jsonPath("$.canManage").value(true))
                .andExpect(jsonPath("$.domainWide.enabled").value(true))
                .andExpect(jsonPath("$.domainWide.affectedUserCount").value(5))
                .andExpect(jsonPath("$.authorRow.authors[0].name").value("Alice"))
                .andExpect(jsonPath("$.policies[0].policyId").value("chosen"))
                .andExpect(jsonPath("$.policies[0].level").value("VIEW"))
                .andExpect(jsonPath("$.policies[0].affectedUserCount").value(3))
                .andExpect(jsonPath("$.candidatePolicies[0].id").value("analysts"));

        http.perform(rpc(VOCABULARY, "{}")).andExpect(status().isOk())
                .andExpect(jsonPath("$.kinds").isArray())
                .andExpect(jsonPath("$.categories.object").exists());

        // Built-in metadata is available to governance, while use still requires a grant.
        http.perform(rpc(SUMMARIES, """
                {"items":[{"kind":"PANEL","id":"builtin-product-panel","name":"System Panel","ownerFacts":%s}]}
                """.formatted(OTHER))).andExpect(status().isOk())
                .andExpect(jsonPath("$.items[0].myPermission.hasAccess").value(false))
                .andExpect(jsonPath("$.items[0].domainWide.supported").value(true))
                .andExpect(jsonPath("$.items[0].domainWide.enabled").value(false));
    }

    @Test
    void actionEditAndExecuteWriteIndependentlyPreserveMultipleScopesAndRequireExplicitScope() throws Exception {
        roles(true);
        var actionDao = mock(io.ontomato.dataengine.dao.ActionDao.class);
        var admin = mock(io.ontomato.dataengine.service.AdminService.class);
        var act = new io.ontomato.dataengine.bean.action.Action();
        act.setId("act-approve");
        act.setDomainId("domain");
        act.setName("Approve");
        act.setStatus(io.ontomato.dataengine.bean.action.Action.STATUS_PUBLISHED);
        act.setTarget(new io.ontomato.dataengine.bean.action.ActionTarget("Order", "id"));
        when(actionDao.queryById("act-approve")).thenReturn(new Object[] { act, List.of() });
        when(admin.getJSONRule("domain")).thenReturn(Map.of("classDef", List.of(
                Map.of("className", "Order", "attrs", List.of(
                        Map.of("name", "id", "enable", true),
                        Map.of("name", "assignee", "enable", true))))));
        var operations = new ManagementOperations(List.of(new io.ontomato.dataengine.service.authorization.ObjectSave(), new AuthorizationPolicies.Operations()));
        var authorization = new AuthorizationService(subjects, store, operations,
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
        var policies = new AuthorizationPolicies(store, operations, authorization, actionDao, admin);
        var svc = new ObjectPermissionService(authorization, policies, store, subjects, principals,
                null, actionDao, null, null, null, null);
        var mvc = MockMvcBuilders.standaloneSetup(new ObjectAuthorizationController(
                new WorkbenchServiceAuthentication("workbench"), identity, authorization, policies, svc, null))
                .setControllerAdvice(new BaseControllerAdvice()).build();
        when(store.domainPolicy("domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
        var target = new ObjectTarget("domain", Kind.ACTION, "act-approve");
        when(store.registeredTarget(target)).thenReturn(true);

        // Changing edit alone calls ONLY replaceActionEdit without touching execute scopes.
        mvc.perform(rpc(CHANGE, """
                {"kind":"ACTION","id":"act-approve","action":"setPolicyGrant","policyId":"chosen","edit":true}
                """)).andExpect(status().isOk());
        verify(store).replaceActionEdit("chosen", target, true);
        verify(store, never()).replaceActionExecute(any(), any(), any());

        // Enabling execute without an explicit scope is refused with 400 (never defaulted to ALL).
        mvc.perform(rpc(CHANGE, """
                {"kind":"ACTION","id":"act-approve","action":"setPolicyGrant","policyId":"chosen","execute":true}
                """)).andExpect(status().isBadRequest());
        mvc.perform(rpc(CHANGE, """
                {"kind":"ACTION","id":"act-approve","action":"setDomainWide","enabled":true}
                """)).andExpect(status().isBadRequest());

        // Passing multiple explicit execute scopes preserves all of them without calling replaceActionEdit.
        mvc.perform(rpc(CHANGE, """
                {"kind":"ACTION","id":"act-approve","action":"setPolicyGrant","policyId":"chosen","execute":true,
                 "scopes":[{"kind":"all"},{"kind":"assigned_to_self","className":"Order","field":"assignee"}]}
                """)).andExpect(status().isOk());
        verify(store).replaceActionExecute("chosen", target, List.of(
                new io.ontomato.dataengine.bean.workflow.GrantScope(io.ontomato.dataengine.bean.workflow.GrantScope.Kind.all, null, null),
                new io.ontomato.dataengine.bean.workflow.GrantScope(io.ontomato.dataengine.bean.workflow.GrantScope.Kind.assigned_to_self, "Order", "assignee")));
    }

    @Test
    void catalogueRecordsOmitSharingWithoutEditAndExpandLadderForView() {
        when(store.effectiveVerb(any(), any())).thenCallRealMethod();
        when(store.registeredTarget(any())).thenReturn(true);
        objectPolicy();
        var operations = new ManagementOperations(List.of(new io.ontomato.dataengine.service.authorization.ObjectSave(), new AuthorizationPolicies.Operations()));
        var authorization = new AuthorizationService(subjects, store, operations,
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
        var policies = new AuthorizationPolicies(store, operations, authorization, null, null);
        var subject = authorization.resolveSubject(new AuthorizationService.VerifiedIdentity(
                "domain", "user", AuthorizationService.CredentialLimit.UNRESTRICTED));
        var panel = new ObjectTarget("domain", Kind.PANEL, "panel");
        var projection = new ObjectTarget("domain", Kind.PROJECTION, "projection");
        var otherAuthor = new OwnerFacts("other", DefinitionState.PUBLISHED);
        var viewPanel = new AuthorizationService.ObjectAccess(panel, Verb.VIEW, otherAuthor);
        assertEquals("PRODUCT_FORBIDDEN", authorization.decide(subject, viewPanel).code());
        when(store.objectGrantsForVerbs(panel, Set.of(Verb.USE, Verb.EDIT), Set.of("test-object-policy")))
                .thenReturn(List.of(new ObjectGrant("test-object-policy", panel, Verb.USE, null)));
        assertTrue(authorization.decide(subject, viewPanel).allowed());
        assertEquals(new AuthorizationPolicies.ProductRecordAccess(false, null),
                policies.productRecordAccess(subject, panel, otherAuthor, true));
        verify(store, never()).domainPolicy(anyString());

        when(store.objectGrantsForVerbs(panel, Set.of(Verb.USE, Verb.EDIT), Set.of("test-object-policy")))
                .thenReturn(List.of(new ObjectGrant("test-object-policy", panel, Verb.EDIT, null)));
        grant(panel, Verb.EDIT, true);
        assertTrue(authorization.decide(subject, viewPanel).allowed());
        when(store.domainPolicy("domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
        when(store.objectGrants(panel, Verb.USE, Set.of("default")))
                .thenReturn(List.of(new ObjectGrant("default", panel, Verb.USE, null)));
        assertEquals(new AuthorizationPolicies.ProductRecordAccess(true, true),
                policies.productRecordAccess(subject, panel, otherAuthor, true));

        grant(projection, Verb.EDIT, true);
        assertThrows(ResponseStatusException.class, () -> policies.productRecordAccess(subject, projection, otherAuthor, true));
    }

    @Test
    void registeredObjectPermissionsAndSummariesReadsReuseTheAdmittedSubject() {
        objectPolicy();
        var operations = new ManagementOperations(List.of(new io.ontomato.dataengine.service.authorization.ObjectSave(), new AuthorizationPolicies.Operations()));
        var authorization = new AuthorizationService(subjects, store, operations,
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
        var policies = new AuthorizationPolicies(store, operations, authorization, null, null);
        var svc = new ObjectPermissionService(authorization, policies, store, subjects, principals,
                null, null, null, null, null, null);
        var controller = new ObjectAuthorizationController(null, identity, authorization, policies, svc, null);
        var subject = authorization.resolveSubject(new AuthorizationService.VerifiedIdentity(
                "domain", "user", AuthorizationService.CredentialLimit.UNRESTRICTED));
        var json = new ObjectMapper();

        WorkbenchPanelRead detailRead = ReflectionTestUtils.invokeMethod(controller, "objectPermissionDetailRead", json);
        WorkbenchPanelRead summariesRead = ReflectionTestUtils.invokeMethod(controller, "objectPermissionSummariesRead", json);
        assertEquals("platform:PermissionPolicy", detailRead.type());
        assertEquals("objectPermissions", detailRead.name());
        assertEquals("objectPermissionSummaries", summariesRead.name());

        var panel = new ObjectTarget("domain", Kind.PANEL, "panel");
        var facts = new OwnerFacts("other", DefinitionState.PUBLISHED);
        Map<String, Object> detailInput = Map.of("kind", "PANEL", "id", "panel", "name", "Sales", "ownerFacts", facts);
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class,
                () -> detailRead.handler().read(subject, detailInput)).getStatusCode());

        grant(panel, Verb.EDIT, true);
        when(store.domainPolicy("domain")).thenReturn(new PolicyRef("member", "default", PolicyKind.OBJECT));
        when(store.objectGrantsForTargets("domain", Kind.PANEL, Set.of("panel"), Set.of("test-object-policy", "default")))
                .thenReturn(List.of(new ObjectGrant("test-object-policy", panel, Verb.EDIT, null)));
        LocaleContextHolder.setLocale(Locale.ENGLISH);
        try {
            var summaries = (ObjectAuthorizationController.SummariesResult) summariesRead.handler().read(subject,
                    Map.of("items", List.of(detailInput)));
            assertEquals(1, summaries.items().size());
            assertEquals("EDIT", summaries.items().getFirst().myPermission().level());
            assertEquals("Edit", summaries.items().getFirst().myPermission().levelLabel());
            assertFalse(summaries.items().getFirst().domainWide().enabled());
        } finally {
            LocaleContextHolder.resetLocaleContext();
        }
    }

    @Test
    void skillEditorAccessUsesAgentCreateForDraftAndEditForAnExistingTarget() throws Exception {
        objectPolicy();
        when(store.managementOperations("domain", Set.of("test-save-policy"))).thenReturn(Set.of("agents.save"));
        http.perform(rpc(SKILL_EDITOR_ACCESS, "{\"agentTarget\":\"draft\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.allowed").value(true));

        http.perform(rpc(SKILL_EDITOR_ACCESS, """
                {"agentTarget":"agent","target":%s,"ownerFacts":%s}
                """.formatted(TARGET, AUTHOR)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.allowed").value(true));
        http.perform(rpc(SKILL_EDITOR_ACCESS, """
                {"agentTarget":"agent","target":%s,"ownerFacts":%s}
                """.formatted(TARGET, OTHER)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.allowed").value(false))
                .andExpect(jsonPath("$.code").value("OBJECT_FORBIDDEN"));
    }

    @Test
    void registeredSkillEditorAccessReusesTheAdmittedSubjectAndChecksTheRealAgent() {
        var authorization = mock(AuthorizationService.class);
        var verified = new AuthorizationService.VerifiedIdentity("domain", "user", AuthorizationService.CredentialLimit.UNRESTRICTED);
        var subject = new AuthorizationService.SubjectContext(verified, null, Map.of(), Set.of(), Set.of());
        var controller = new ObjectAuthorizationController(null, identity, authorization, null, null, null);
        WorkbenchPanelRead read = ReflectionTestUtils.invokeMethod(controller, "skillEditorAccessRead", new ObjectMapper());
        var create = io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.AGENT);
        var edit = new AuthorizationService.ObjectAccess(AGENT, Verb.EDIT, new OwnerFacts("owner", DefinitionState.PUBLISHED));
        var allowed = new AuthorizationService.Decision(true, null, null);
        var denied = new AuthorizationService.Decision(false, "OBJECT_FORBIDDEN", "Agent edit denied");
        when(authorization.decide(subject, create)).thenReturn(allowed);
        when(authorization.decide(subject, edit)).thenReturn(denied);

        assertSame(allowed, read.handler().read(subject, Map.of("agentTarget", "draft")));
        assertSame(denied, read.handler().read(subject, Map.of("agentTarget", "agent",
            "target", Map.of("domainId", "domain", "kind", "AGENT", "id", "agent"),
            "ownerFacts", Map.of("ownerId", "owner", "state", "PUBLISHED"))));
        verify(authorization).decide(subject, create);
        verify(authorization).decide(subject, edit);
        verifyNoMoreInteractions(authorization);
        verifyNoInteractions(identity);
    }

    @Test
    void skillEditorAccessRejectsMismatchedOrMalformedTargetsBeforePermissionResolution() throws Exception {
        http.perform(rpc(SKILL_EDITOR_ACCESS, "{\"agentTarget\":\"draft\",\"target\":%s}".formatted(TARGET)))
                .andExpect(status().isBadRequest());
        http.perform(rpc(SKILL_EDITOR_ACCESS, """
                {"agentTarget":"other","target":%s,"ownerFacts":%s}
                """.formatted(TARGET, AUTHOR)))
                .andExpect(status().isBadRequest());
        http.perform(rpc(SKILL_EDITOR_ACCESS, """
                {"agentTarget":"agent","target":%s,"ownerFacts":%s}
                """.formatted(TARGET.replace(":\"domain\"", ":\"foreign\""), AUTHOR)))
                .andExpect(status().isForbidden());
        verifyNoInteractions(subjects, store);
    }

    @Test
    void authoredJavaEntriesIncludesAllEntriesOfAuthoredAndCoauthoredDomainAppsOnly() {
        var applications = mock(io.ontomato.dataengine.applications.ApplicationCatalog.class);
        var authoredApp = com.alibaba.fastjson2.JSONObject.of(
                "id", "app-authored", "domainId", "domain", "ownerUserId", "author-1", "coauthorIds", List.of());
        var coauthoredApp = com.alibaba.fastjson2.JSONObject.of(
                "id", "app-coauthored", "domainId", "domain", "ownerUserId", "other", "coauthorIds", List.of("author-1"));
        var othersApp = com.alibaba.fastjson2.JSONObject.of(
                "id", "app-other", "domainId", "domain", "ownerUserId", "other", "coauthorIds", List.of());
        var builtinApp = com.alibaba.fastjson2.JSONObject.of(
                "id", "home", "ownerUserId", "author-1", "coauthorIds", List.of());
        var mainUse = new io.ontomato.dataengine.applications.ApplicationPanelUse(
                "main", "main", "p1", "/applications/app-authored/main", null, Map.of("en", "Main"),
                null, null, null, null, null, null, true);
        var detailUse = new io.ontomato.dataengine.applications.ApplicationPanelUse(
                "detail", "detail", "p2", "/applications/app-authored/detail", null, Map.of("en", "Detail"),
                null, null, null, null, null, null, false);
        var coUse = new io.ontomato.dataengine.applications.ApplicationPanelUse(
                "overview", "overview", "p3", "/applications/app-coauthored/overview", null, Map.of("en", "Overview"),
                null, null, null, null, null, null, true);
        var otherUse = new io.ontomato.dataengine.applications.ApplicationPanelUse(
                "main", "main", "p4", "/applications/app-other/main", null, Map.of("en", "Main"),
                null, null, null, null, null, null, true);
        var builtinUse = new io.ontomato.dataengine.applications.ApplicationPanelUse(
                "home", "home", "p5", "/home", null, Map.of("en", "Home"),
                null, null, null, null, null, null, true);
        when(applications.entriesInDomain("domain")).thenReturn(List.of(
                new io.ontomato.dataengine.applications.ApplicationCatalog.ApplicationEntries(authoredApp, List.of(mainUse, detailUse)),
                new io.ontomato.dataengine.applications.ApplicationCatalog.ApplicationEntries(coauthoredApp, List.of(coUse)),
                new io.ontomato.dataengine.applications.ApplicationCatalog.ApplicationEntries(othersApp, List.of(otherUse)),
                new io.ontomato.dataengine.applications.ApplicationCatalog.ApplicationEntries(builtinApp, List.of(builtinUse))));

        var svc = new ObjectPermissionService(null, null, store, subjects, principals,
                applications, null, null, null, null, null);
        assertEquals(List.of("app-authored/main", "app-authored/detail", "app-coauthored/overview"),
                svc.authoredJavaEntries("domain", "author-1"));
        assertEquals(List.of("app-coauthored/overview", "app-other/main"),
                svc.authoredJavaEntries("domain", "other"));
        assertEquals(List.of(), svc.authoredJavaEntries("domain", "outsider"));
    }

    private void objectPolicy() {
        when(subjects.resolveRoles("domain", "user")).thenReturn(
                new RoleResolution(Set.of("test-role"), Set.of("test-role"), List.of(), Set.of(), Map.of(), false));
        when(store.policies("domain", Set.of("test-role")))
                .thenReturn(List.of(new PolicyRef("test-role", "test-object-policy", PolicyKind.OBJECT),
                        new PolicyRef("test-role", "test-save-policy", PolicyKind.MANAGEMENT)));
    }

    private void grant(ObjectTarget target, Verb verb, boolean allowed) {
        when(store.registeredTarget(target)).thenReturn(true);
        when(store.objectGrants(target, verb, Set.of("test-object-policy")))
                .thenReturn(allowed ? List.of(new ObjectGrant("test-object-policy", target, verb, null)) : List.of());
    }

    private void roles(boolean manager) {
        when(subjects.resolveRoles("domain", "user")).thenReturn(
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), manager));
    }

    private static String publication(String facts, String access) {
        return """
                {"target":%s,"ownerFacts":%s,"access":%s}
                """.formatted(TARGET, facts, access);
    }

    private static MockHttpServletRequestBuilder rpc(String path, String input) {
        return post(path).header(WorkbenchServiceAuthentication.HEADER, "workbench")
                .contentType(MediaType.APPLICATION_JSON).content(input);
    }
}
