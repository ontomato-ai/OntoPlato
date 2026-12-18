package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationAccessInspector.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Match;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

class AuthorizationAccessInspectorTest {
    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final JdbcAuthorizationStore store = mock(JdbcAuthorizationStore.class);
    private final WorkflowDao workflows = mock(WorkflowDao.class);
    private final ActionDao actions = mock(ActionDao.class);
    private final ApplicationCatalog applications = mock(ApplicationCatalog.class);
    private final MemberCapabilityGrantLookup workflowGrants = mock(MemberCapabilityGrantLookup.class);
    private final ManagementOperations operations = new ManagementOperations(List.of(new AuthorizationPolicies.Operations()));
    private final AuthorizationService authorization = new AuthorizationService(subjects, store, operations,
            workflowGrants, mock(UserPermissionSvc.class));
    private final AuthorizationPolicies policies = new AuthorizationPolicies(store, operations, authorization, actions, null);
    private final AuthorizationAccessInspector inspector =
            new AuthorizationAccessInspector(authorization, store, policies, workflows, workflowGrants, actions, applications);
    private static final ObjectTarget ENTRY = new ObjectTarget("domain", Kind.ENTRY, "app/use");
    private static final ObjectTarget ACTION = new ObjectTarget("domain", Kind.ACTION, "approve");

    @BeforeEach
    void setUp() {
        when(store.isPublishedAction(any())).thenReturn(true);
        when(store.registeredTarget(any())).thenReturn(true);
        when(subjects.resolveRoles("domain", "subject")).thenReturn(roles(Set.of("approver", "reviewer", "viewer"), false));
        when(store.policies("domain", Set.of("approver", "reviewer", "viewer"))).thenReturn(List.of(
                new PolicyRef("approver", "shared", PolicyKind.OBJECT),
                new PolicyRef("reviewer", "shared", PolicyKind.OBJECT),
                new PolicyRef("viewer", "shared", PolicyKind.MANAGEMENT)));
        when(store.domainObjectPolicyNames("domain")).thenReturn(Map.of("shared", "Shared Policy"));
        when(store.domainRoleNames("domain")).thenReturn(Map.of("approver", "Approver", "reviewer", "Reviewer"));
        when(applications.admitRegisteredEntry(eq("app/use"), any())).thenReturn(ApplicationCatalog.EntryOpenDecision.ALLOWED);
    }

    @Test
    void suppliedPublishedFactsCannotOpenStoredPrivatePanelsOrProjections() {
        var supplied = new OwnerFacts("subject", DefinitionState.PUBLISHED);
        var stored = new OwnerFacts("real-author", DefinitionState.DRAFT, List.of("coauthor"));
        var inspected = new java.util.ArrayList<InspectItem>();
        var requests = new java.util.ArrayList<ObjectAccess>();
        var subject = authorization.resolveSubject(new VerifiedIdentity("domain", "subject", CredentialLimit.UNRESTRICTED));
        for (var kind : List.of(Kind.PANEL, Kind.PROJECTION)) {
            var target = new ObjectTarget("domain", kind, "stored-draft");
            var wildcard = grant(new ObjectTarget("domain", kind, "*"), Verb.USE, null);
            when(store.storedOwnerFacts(target)).thenReturn(stored);
            when(store.publishedObjectFacts("domain", kind)).thenReturn(Map.of(target.id(), stored));
            when(store.objectKeysByVerb("domain", kind, Set.of(Verb.USE, Verb.EDIT), Set.of("shared")))
                    .thenReturn(Map.of(Verb.USE, Set.of("*")));
            when(store.objectGrantsForVerbs(target, Set.of(Verb.USE, Verb.EDIT), Set.of("shared"))).thenReturn(List.of(wildcard));
            var access = new ObjectAccess(target, Verb.USE, supplied);
            assertEquals("PRIVATE_DRAFT", authorization.decide(subject, access).code());
            assertEquals("PRIVATE_DRAFT", authorization.decideObjectWithGrants(subject, access, List.of(wildcard)).code());
            assertFalse(authorization.readObjectRanges(subject, kind, Set.of(Verb.USE)).get(Verb.USE)
                    .admits(target.id(), stored.ownerId()));
            requests.add(access);
            inspected.add(new InspectItem(kind, target.id(), Verb.USE, supplied));
        }
        assertTrue(authorization.decideBatch(subject, requests).stream()
                .allMatch(result -> "PRIVATE_DRAFT".equals(result.code())));
        var results = inspector.inspectAccess(caller(true), request(inspected, null), GovernancePanelCopy.of("en")).items();
        assertEquals(2, results.size());
        assertTrue(results.stream().allMatch(result -> !result.allowed() && "PRIVATE_DRAFT".equals(result.code())
                && result.sources().isEmpty()));
    }

    @Test
    void managementReadIsRequiredBeforeReadingSubjectOrCatalogs() {
        var error = assertThrows(ResponseStatusException.class,
                () -> inspector.inspectAccess(caller(false), request(List.of(), null), GovernancePanelCopy.of("en")));
        assertEquals(HttpStatus.FORBIDDEN, error.getStatusCode());
        verify(subjects, never()).resolveRoles("domain", "subject");
        verify(store, never()).objectGrants(any(), any(), any());
        verify(store, never()).policyRoleIds(any(), any());
        verifyNoInteractions(workflows, actions, workflowGrants);
    }

    @Test
    void explainsEntryOwnershipAndPoliciesUsingInspectedSubject() {
        var panel = new ObjectTarget("domain", Kind.PANEL, "dashboard");
        var draft = new ObjectTarget("domain", Kind.AGENT, "draft");
        var metric = new ObjectTarget("domain", Kind.METRIC, "metric");
        when(store.objectGrants(ENTRY, Verb.ENTER, Set.of("shared"))).thenReturn(List.of(grant(ENTRY, Verb.ENTER, null)));
        when(store.objectGrantsForVerbs(panel, Set.of(Verb.USE, Verb.EDIT), Set.of("shared")))
                .thenReturn(List.of(grant(panel, Verb.USE, null)));
        when(store.objectGrantsForVerbs(draft, Set.of(Verb.VIEW, Verb.EDIT), Set.of("shared")))
                .thenReturn(List.of(grant(draft, Verb.VIEW, null)));
        when(store.objectGrantsForVerbs(metric, Set.of(Verb.USE, Verb.EDIT), Set.of("shared")))
                .thenReturn(List.of(grant(metric, Verb.USE, null)));
        when(store.policyRoleIds("domain", "selected")).thenReturn(Set.of("reviewer", "other"));

        var result = inspector.inspectAccess(caller(true), request(List.of(
                new InspectItem(Kind.PANEL, "dashboard", Verb.USE, new OwnerFacts("subject", DefinitionState.PUBLISHED)),
                new InspectItem(Kind.AGENT, "draft", Verb.VIEW, new OwnerFacts("other", DefinitionState.DRAFT)),
                new InspectItem(Kind.METRIC, "metric", Verb.USE, null),
                new InspectItem(Kind.PROJECTION, "missing-grant", Verb.USE, null)), null), GovernancePanelCopy.of("en"));

        var policy = Source.policy("shared", List.of("approver", "reviewer"), null, "Approver, Reviewer → Shared Policy", null);
        assertTrue(result.entry().allowed());
        assertEquals(List.of(policy), result.entry().sources());
        assertEquals("Panel", result.items().get(0).kindLabel());
        assertEquals("Use", result.items().get(0).levelLabel());
        assertEquals(List.of(Source.ownership("subject", "Author"), policy),
                result.items().get(0).sources());
        assertFalse(result.items().get(1).allowed());
        assertEquals("PRIVATE_DRAFT", result.items().get(1).code());
        assertTrue(result.items().get(1).sources().isEmpty());
        assertTrue(result.items().get(2).allowed());
        assertEquals(List.of(policy), result.items().get(2).sources());
        assertFalse(result.items().get(3).allowed());
        assertEquals(Set.of("reviewer", "other"), result.targetPolicyRoleIds());
        assertEquals(Set.of("approver", "reviewer", "viewer"), result.subjectRoleIds());
    }

    @Test
    void entryInspectionAttributesAuthorAndCoauthorAccessWithoutPolicyGrants() {
        when(applications.entryOwnerFacts("domain", "app/use"))
                .thenReturn(new OwnerFacts("subject", DefinitionState.PUBLISHED, List.of("coauthor")));
        when(store.objectGrants(ENTRY, Verb.ENTER, Set.of("shared"))).thenReturn(List.of());

        var authorResult = inspector.inspectAccess(caller(true), request(List.of(), null), GovernancePanelCopy.of("en"));
        assertTrue(authorResult.entry().allowed());
        assertEquals(List.of(Source.ownership("subject", "Author")), authorResult.entry().sources());

        when(subjects.resolveRoles("domain", "coauthor")).thenReturn(roles(Set.of(), false));
        when(store.policies("domain", Set.of())).thenReturn(List.of());
        var coauthorResult = inspector.inspectAccess(caller(true),
                new InspectRequest("coauthor", "app/use", null, List.of(), null), GovernancePanelCopy.of("en"));
        assertTrue(coauthorResult.entry().allowed());
        assertEquals(List.of(Source.ownership("subject", "Author")), coauthorResult.entry().sources());

        when(subjects.resolveRoles("domain", "outsider")).thenReturn(roles(Set.of(), false));
        var outsiderResult = inspector.inspectAccess(caller(true),
                new InspectRequest("outsider", "app/use", null, List.of(), null), GovernancePanelCopy.of("en"));
        assertFalse(outsiderResult.entry().allowed());
        assertEquals("ENTRY_FORBIDDEN", outsiderResult.entry().code());
        assertTrue(outsiderResult.entry().sources().isEmpty());

        // An unregistered or deleted entry is denied even for the application's author.
        var deletedEntry = new ObjectTarget("domain", Kind.ENTRY, "app/deleted");
        when(applications.entryOwnerFacts("domain", "app/deleted")).thenReturn(null);
        when(store.registeredTarget(deletedEntry)).thenReturn(false);
        when(store.objectGrants(deletedEntry, Verb.ENTER, Set.of("shared")))
                .thenReturn(List.of(grant(deletedEntry, Verb.ENTER, null)));
        var deletedResult = inspector.inspectAccess(caller(true),
                new InspectRequest("subject", "app/deleted", null, List.of(), null), GovernancePanelCopy.of("en"));
        assertFalse(deletedResult.entry().allowed());
        assertEquals("ENTRY_FORBIDDEN", deletedResult.entry().code());
        assertTrue(deletedResult.entry().sources().isEmpty());
    }

    @Test
    void accessCheckShowsWildcardSourceWhenEntryStillLacksPanelUse() {
        var wildcard = new ObjectTarget("domain", Kind.ENTRY, "app/*");
        when(store.objectGrants(ENTRY, Verb.ENTER, Set.of("shared"))).thenReturn(List.of(grant(wildcard, Verb.ENTER, null)));
        when(store.registeredTarget(ENTRY)).thenReturn(true);
        when(applications.admitRegisteredEntry(eq("app/use"), any())).thenReturn(
                ApplicationCatalog.EntryOpenDecision.forbidden("OBJECT_FORBIDDEN", "The panel cannot be used"));

        var entry = inspector.inspectAccess(caller(true), request(List.of(), null), GovernancePanelCopy.of("en")).entry();
        assertFalse(entry.allowed());
        assertEquals("OBJECT_FORBIDDEN", entry.code());
        assertEquals("app/*", entry.sources().getFirst().wildcardKey());
    }

    @Test
    void builtinPanelsNeedTheSameUseGrantAsOtherPanels() {
        var id = "builtin-product-dashboard";
        var target = new ObjectTarget("domain", Kind.PANEL, id);
        var request = request(List.of(new InspectItem(Kind.PANEL, id, Verb.USE, null)), null);
        assertFalse(inspector.inspectAccess(caller(true), request, GovernancePanelCopy.of("en")).items().getFirst().allowed());
        when(store.objectGrantsForVerbs(target, Set.of(Verb.USE, Verb.EDIT), Set.of("shared")))
                .thenReturn(List.of(grant(target, Verb.USE, null)));
        var granted = inspector.inspectAccess(caller(true), request, GovernancePanelCopy.of("en")).items().getFirst();
        assertTrue(granted.allowed());
        assertEquals("policy", granted.sources().getFirst().type());
    }

    @Test
    void combinesEffectiveScopesAndChecksEachTargetAgainstItsClassAndValues() {
        var action = action("domain", Action.STATUS_PUBLISHED);
        when(actions.queryById("approve")).thenReturn(new Object[]{action, null});
        var self = new GrantScope(GrantScope.Kind.assigned_to_self, "Order", "assignee");
        var noRoots = new GrantScope(GrantScope.Kind.self_subtree, "Order", "team");
        when(store.objectGrants(ACTION, Verb.EXECUTE, Set.of("shared")))
                .thenReturn(List.of(grant(ACTION, Verb.EXECUTE, self), grant(ACTION, Verb.EXECUTE, noRoots)));
        var stepScope = new Match("Order", "initiator", List.of("workflow-user"));
        when(workflows.queryList(Workflow.STATUS_ACTIVE, "domain")).thenReturn(List.of(
                workflow("live", 3, step(1, "approve"), step(2, "approve"), step(3, "other"), null),
                workflow("unversioned", null, step(1, "approve"))));
        when(workflowGrants.stepAdmissions("subject", "domain", "live", 3))
                .thenReturn(Map.of(2, new Admission(false, List.of(stepScope)), 3, Admission.ALL));

        var summary = inspectAction(null);
        assertTrue(summary.allowed());
        assertEquals(Set.of(self, new GrantScope(GrantScope.Kind.initiated_by_self, "Order", "initiator")),
                Set.copyOf(summary.effectiveScopes()));
        assertEquals(List.of(
                Source.policy("shared", List.of("approver", "reviewer"), self,
                        "Approver, Reviewer → Shared Policy · Assigned to self (Order.assignee)", null),
                Source.workflowStep(new WorkflowStepAction("approve", "live", "Review", 3, 2, "Approval"),
                        "Workflow step · Review v3 step 2")),
                summary.sources());

        var checked = inspectAction(List.of(
                target("1", "Order", Map.of("assignee", "subject")),
                target("2", "Order", Map.of("initiator", List.of("other", "workflow-user"))),
                target("3", "Order", Map.of("assignee", "other")),
                target("4", "OtherClass", Map.of("assignee", "subject")),
                target("5", "Order", Map.of("assignee", "other", "initiator", "other"))));
        assertTrue(checked.allowed());
        assertNull(checked.effectiveScopes());
        assertEquals(List.of(true, true, false, false, false),
                checked.targetDecisions().stream().map(ActionTargetResult::allowed).toList());
        assertEquals("ACTION_SCOPE_UNVERIFIABLE", checked.targetDecisions().get(2).code());
        assertEquals("ACTION_TARGET_OUT_OF_SCOPE", checked.targetDecisions().get(3).code());
        assertEquals("ACTION_TARGET_OUT_OF_SCOPE", checked.targetDecisions().get(4).code());
    }

    @Test
    void admitsAnActionThroughTheWorkflowStepGrant() {
        when(actions.queryById("approve")).thenReturn(new Object[]{
                action("domain", Action.STATUS_PUBLISHED), null});
        when(workflows.queryList(Workflow.STATUS_ACTIVE, "domain")).thenReturn(List.of(workflow("live", 2, step(1, "approve"))));
        when(workflowGrants.stepAdmissions("subject", "domain", "live", 2)).thenReturn(Map.of(1, Admission.ALL));
        var target = List.of(target("1", "Order", null));
        var workflow = inspectAction(target);
        assertTrue(workflow.targetDecisions().getFirst().allowed());
        assertEquals(List.of("workflow_step"), workflow.sources().stream().map(Source::type).toList());

    }

    @Test
    void aWorkflowGrantCannotExposeAnotherAuthorsDraftOrAnotherDomainsAction() {
        when(workflows.queryList(Workflow.STATUS_ACTIVE, "domain")).thenReturn(List.of(workflow("live", 1, step(1, "approve"))));
        when(workflowGrants.stepAdmissions("subject", "domain", "live", 1)).thenReturn(Map.of(1, Admission.ALL));
        when(actions.queryById("approve")).thenReturn(new Object[]{
                action("domain", Action.STATUS_PENDING_REVIEW), null});
        var draft = inspectAction(null);
        assertFalse(draft.allowed());
        assertEquals("PRIVATE_DRAFT", draft.code());
        assertTrue(draft.sources().isEmpty());

        when(actions.queryById("approve")).thenReturn(new Object[]{
                action("other", Action.STATUS_PUBLISHED), null});
        var foreign = inspectAction(null);
        assertFalse(foreign.allowed());
        assertTrue(foreign.sources().isEmpty());
        verifyNoInteractions(workflowGrants);
    }

    private ItemResult inspectAction(List<ActionTargetInput> targets) {
        return inspector.inspectAccess(caller(true), request(
                List.of(new InspectItem(Kind.ACTION, "approve", Verb.EXECUTE,
                        new OwnerFacts("subject", DefinitionState.PUBLISHED))), targets), GovernancePanelCopy.of("en")).items().getFirst();
    }

    private static InspectRequest request(List<InspectItem> items, List<ActionTargetInput> targets) {
        return new InspectRequest("subject", "app/use", "selected", items, targets);
    }

    private static SubjectContext caller(boolean admin) {
        return new SubjectContext(new VerifiedIdentity("domain", "caller", CredentialLimit.UNRESTRICTED),
                roles(Set.of(), admin), Map.of(), Set.of(), Set.of());
    }

    private static RoleResolution roles(Set<String> ids, boolean admin) {
        return new RoleResolution(ids, ids, List.of(), Set.of(), Map.of(), admin);
    }

    private static ObjectGrant grant(ObjectTarget target, Verb verb, GrantScope scope) {
        return new ObjectGrant("shared", target, verb, scope);
    }

    private static ActionTargetInput target(String id, String kind, Map<String, Object> fields) {
        return new ActionTargetInput("approve", kind, id, fields);
    }

    private static Action action(String domain, String status) {
        var action = new Action();
        action.setId("approve");
        action.setDomainId(domain);
        action.setStatus(status);
        action.setCreatedBy("other");
        return action;
    }

    private static Workflow workflow(String id, Integer version, WorkflowStep... steps) {
        var workflow = new Workflow();
        workflow.setId(id);
        workflow.setName("Review");
        workflow.setVersion(version);
        workflow.setSteps(Arrays.asList(steps));
        return workflow;
    }

    private static WorkflowStep step(int no, String actionId) {
        var step = new WorkflowStep();
        step.setStepNo(no);
        step.setActionId(actionId);
        step.setName("Approval");
        step.setScope(GrantScope.Kind.initiated_by_self);
        return step;
    }
}
