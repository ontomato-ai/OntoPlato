package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

class AuthorizationPoliciesTest {
    private static final String DOMAIN = "d1";
    private static final String POLICY = "p1";

    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final JdbcAuthorizationStore store = mock(JdbcAuthorizationStore.class);
    private final ActionDao actions = mock(ActionDao.class);
    private final AdminService admin = mock(AdminService.class);
    private final MetricViewDao metrics = mock(MetricViewDao.class);
    private final ManagementOperations operations = new ManagementOperations(List.of(
            new AuthorizationPolicies.Operations(),
            () -> List.of(
                    new ManagementOperations.Operation("mcp.services.list", "List MCP services",
                            ManagementOperations.Access.READ),
                    new ManagementOperations.Operation("production-environment.publish", "Publish production",
                            ManagementOperations.Access.CHANGE))));
    private final AuthorizationService authorization = new AuthorizationService(
            subjects, store, operations, mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
    private final AuthorizationPolicies policies = new AuthorizationPolicies(store, operations, authorization, actions, admin, null, metrics, null);

    private SubjectContext adminCtx;
    private SubjectContext readOnlyCtx;

    @BeforeEach
    void setUp() {
        var identity = new VerifiedIdentity(DOMAIN, "admin", CredentialLimit.UNRESTRICTED);
        when(subjects.resolveRoles(DOMAIN, "admin")).thenReturn(
                new RoleResolution(Set.of("admin-role"), Set.of("admin-role"), List.of(), Set.of(), Map.of(), true));
        when(store.policies(DOMAIN, Set.of("admin-role"))).thenReturn(List.of());
        adminCtx = authorization.resolveSubject(identity);

        var viewerIdentity = new VerifiedIdentity(DOMAIN, "viewer", CredentialLimit.UNRESTRICTED);
        when(subjects.resolveRoles(DOMAIN, "viewer")).thenReturn(
                new RoleResolution(Set.of("viewer-role"), Set.of("viewer-role"), List.of(), Set.of(), Map.of(), false));
        when(store.policies(DOMAIN, Set.of("viewer-role"))).thenReturn(
                List.of(new PolicyRef("viewer-role", "mgmt-read", PolicyKind.MANAGEMENT)));
        when(store.managementGroups(DOMAIN, Set.of("mgmt-read")))
                .thenReturn(Map.of("authorization", ManagementOperations.Access.READ));
        readOnlyCtx = authorization.resolveSubject(viewerIdentity);
    }

    @Test
    void firstOpeningUsesOwnershipAndQueuesBorrowedDefinitions() {
        var fixture = openingCandidates();
        var borrower = new SubjectContext(readOnlyCtx.identity(), readOnlyCtx.roles(), Map.of(),
                Set.of("borrowed-use"), readOnlyCtx.managementPolicyIds());
        when(store.objectGrants(fixture.metric().target(), Verb.USE, borrower.objectPolicyIds()))
                .thenReturn(List.of(new ObjectGrant("borrowed-use", fixture.metric().target(), Verb.USE, null)));
        assertTrue(authorization.decide(borrower, new ObjectAccess(fixture.metric().target(), Verb.USE,
                new OwnerFacts("someone-else", DefinitionState.PUBLISHED))).allowed());
        var receipt = policies.grantInitialEntries(borrower, Set.of(fixture.entry().id()), fixture.candidates(),
                Map.of(fixture.entry().id(), "13"));

        assertEquals(List.of("Runs the report"), receipt.granted());
        assertEquals(List.of("Borrowed metric"), receipt.pending());
        verify(store).grantObject(new ObjectGrant(POLICY, fixture.entry(), Verb.ENTER, null));
        verify(store).grantObject(fixture.action());
        verify(store, never()).grantObject(fixture.metric());
        verify(store).addPendingGrant(new PendingGrant(0, "application", "13", "viewer", fixture.entry(), fixture.metric()));
    }

    @Test
    void firstOpeningWithGovernanceChangeGrantsTheSameTree() {
        var fixture = openingCandidates();
        when(store.managementGroups(DOMAIN, readOnlyCtx.managementPolicyIds()))
                .thenReturn(Map.of("authorization", ManagementOperations.Access.CHANGE));
        var receipt = policies.grantInitialEntries(readOnlyCtx, Set.of(fixture.entry().id()), fixture.candidates(),
                Map.of(fixture.entry().id(), "13"));

        assertEquals(List.of("Runs the report", "Borrowed metric"), receipt.granted());
        assertTrue(receipt.pending().isEmpty());
        verify(store).grantObject(fixture.action());
        verify(store).grantObject(fixture.metric());
        verify(store, never()).addPendingGrant(any());
    }

    private record OpeningFixture(ObjectTarget entry, ObjectGrant action, ObjectGrant metric,
                                  List<AuthorizationPolicies.EntryContentCandidates> candidates) {}

    private OpeningFixture openingCandidates() {
        when(store.domainPolicy(DOMAIN)).thenReturn(new PolicyRef("domain-role", POLICY, PolicyKind.OBJECT));
        var entry = new ObjectTarget(DOMAIN, Kind.ENTRY, "app-reports/home");
        var action = new Action();
        action.setId("run-report");
        action.setDomainId(DOMAIN);
        action.setStatus(Action.STATUS_PUBLISHED);
        action.setCreatedBy("viewer");
        when(actions.queryById(action.getId())).thenReturn(new Object[] {action});
        when(admin.getJSONRule(DOMAIN)).thenReturn(Map.of());
        var metric = new MetricView();
        metric.setId("shared-metric");
        metric.setDomainId(DOMAIN);
        metric.setCreatedBy("someone-else");
        when(metrics.queryById(metric.getId(), DOMAIN)).thenReturn(new Object[] {metric});
        var scope = new GrantScope(GrantScope.Kind.all, null, null);
        var candidates = List.of(new AuthorizationPolicies.EntryContentCandidates(entry.id(), List.of(
                new AuthorizationPolicies.EntryContentFact(Kind.ACTION, action.getId(), Verb.EXECUTE, false, scope, null, "Runs the report"),
                new AuthorizationPolicies.EntryContentFact(Kind.METRIC, metric.getId(), Verb.USE, false, null, null, "Borrowed metric"))));
        return new OpeningFixture(entry,
                new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ACTION, action.getId()), Verb.EXECUTE, scope),
                new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.METRIC, metric.getId()), Verb.USE, null), candidates);
    }

    @Test
    void listsGroupCatalogAndReplacesManagementGroupsAtomically() {
        var catalog = policies.managementGroupCatalog(GovernancePanelCopy.of("en"));
        assertEquals(List.of("authorization", "mcp", "production-environment"),
                catalog.stream().map(AuthorizationPolicies.ManagementGroupCatalogEntry::groupId).toList());
        assertEquals(List.of(ManagementOperations.Access.READ, ManagementOperations.Access.CHANGE),
                catalog.get(0).levels());
        assertEquals(List.of(ManagementOperations.Access.READ), catalog.get(1).levels());
        assertEquals(List.of(ManagementOperations.Access.CHANGE), catalog.get(2).levels());

        when(store.managementGroups(DOMAIN, Set.of(POLICY))).thenReturn(Map.of(
                "authorization", ManagementOperations.Access.READ,
                "mcp", ManagementOperations.Access.READ));

        assertEquals(Map.of(
                "authorization", ManagementOperations.Access.READ,
                "mcp", ManagementOperations.Access.READ),
                policies.listManagementGroups(readOnlyCtx, POLICY));

        policies.replaceManagementGroups(adminCtx, POLICY, Map.of(
                "authorization", ManagementOperations.Access.CHANGE));
        verify(store).revokeManagementGroup(DOMAIN, POLICY, "mcp");
        verify(store).grantManagementGroup(DOMAIN, POLICY, "authorization", ManagementOperations.Access.CHANGE);
        verify(store, never()).revokeManagementGroup(DOMAIN, POLICY, "authorization");

        assertThrows(IllegalArgumentException.class,
                () -> policies.replaceManagementGroups(adminCtx, POLICY,
                        Map.of("unknown-group", ManagementOperations.Access.READ)));
        assertThrows(IllegalArgumentException.class,
                () -> policies.replaceManagementGroups(adminCtx, POLICY,
                        Map.of("mcp", ManagementOperations.Access.CHANGE)));
        assertThrows(IllegalArgumentException.class,
                () -> policies.replaceManagementGroups(adminCtx, POLICY,
                        Map.of("production-environment", ManagementOperations.Access.READ)));
        var duplicate = assertThrows(ResponseStatusException.class,
                () -> policies.replaceManagementGroups(adminCtx, POLICY, List.of(
                        new ManagementGroupGrant("authorization", ManagementOperations.Access.READ),
                        new ManagementGroupGrant("authorization", ManagementOperations.Access.CHANGE))));
        assertEquals(HttpStatus.BAD_REQUEST, duplicate.getStatusCode());

        var forbidden = assertThrows(ResponseStatusException.class,
                () -> policies.replaceManagementGroups(readOnlyCtx, POLICY,
                        Map.of("authorization", ManagementOperations.Access.READ)));
        assertEquals(HttpStatus.FORBIDDEN, forbidden.getStatusCode());
    }

    @Test
    void replacesObjectGrantsValidatingActionScopesAndClassLevelCreate() {
        var ticketAction = new Action();
        ticketAction.setId("approve");
        ticketAction.setDomainId(DOMAIN);
        ticketAction.setStatus(Action.STATUS_PUBLISHED);
        ticketAction.setTarget(new ActionTarget("Ticket", "id"));
        when(actions.queryById("approve")).thenReturn(new Object[] { ticketAction });
        when(admin.getJSONRule(DOMAIN)).thenReturn(Map.of("classDef", List.of(
                Map.of("className", "Ticket", "attrs", List.of(Map.of("name", "assignee", "enable", true))))));

        var oldEntry = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ENTRY, "app-a/old"), Verb.ENTER, null);
        var keptAgentUse = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-1"), Verb.USE, null);
        when(store.policyObjectGrants(DOMAIN, POLICY)).thenReturn(List.of(oldEntry, keptAgentUse));

        var newEntry = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ENTRY, "app-a/new"), Verb.ENTER, null);
        var agentView = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-1"), Verb.VIEW, null);
        var createAgent = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.AGENT, ""), Verb.CREATE, null);
        var scopedAction = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ACTION, "approve"), Verb.EXECUTE,
                new GrantScope(GrantScope.Kind.assigned_to_self, "Ticket", "assignee"));

        policies.replaceObjectGrants(adminCtx, POLICY, List.of(keptAgentUse, newEntry, agentView, createAgent, scopedAction));

        verify(store).revokeObject(oldEntry);
        verify(store, never()).revokeObject(keptAgentUse);
        verify(store, never()).grantObject(keptAgentUse);
        verify(store).grantObject(newEntry);
        verify(store).grantObject(agentView);
        verify(store).grantObject(createAgent);
        verify(store).grantObject(scopedAction);
    }

    @Test
    void rejectsCrossDomainGrantsAndInvalidScopes() {
        var crossDomain = new ObjectGrant(POLICY, new ObjectTarget("other", Kind.ENTRY, "app/e1"), Verb.ENTER, null);
        var ex = assertThrows(ResponseStatusException.class,
                () -> policies.replaceObjectGrants(adminCtx, POLICY, List.of(crossDomain)));
        assertEquals(HttpStatus.FORBIDDEN, ex.getStatusCode());

        var noTargetAction = new Action();
        noTargetAction.setId("sync");
        noTargetAction.setDomainId(DOMAIN);
        noTargetAction.setStatus(Action.STATUS_PUBLISHED);
        when(actions.queryById("sync")).thenReturn(new Object[] { noTargetAction });
        when(admin.getJSONRule(DOMAIN)).thenReturn(Map.of("classDef", List.of()));

        var badScope = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ACTION, "sync"), Verb.EXECUTE,
                new GrantScope(GrantScope.Kind.assigned_to_self, "Ticket", "assignee"));
        assertThrows(IllegalArgumentException.class,
                () -> policies.replaceObjectGrants(adminCtx, POLICY, List.of(badScope)));
    }

    @Test
    void revokesEntriesAndOnlyTheAcceptedObjects() {
        var entry = new ObjectTarget(DOMAIN, Kind.ENTRY, "app-a/approval");
        var panelGrant = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.USE, null);

        policies.revokeEntries(adminCtx, POLICY, List.of(entry), List.of(panelGrant), GovernancePanelCopy.of("en"));

        verify(store).revokeObject(new ObjectGrant(POLICY, entry, Verb.ENTER, null));
        verify(store).revokeObject(panelGrant);
    }

    @Test
    void rejectsEntryRemovalThroughTheObjectListAndCrossDomainRemoval() {
        var entryAsObject = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ENTRY, "app-a/approval"), Verb.ENTER, null);
        assertThrows(ResponseStatusException.class,
                () -> policies.revokeEntries(adminCtx, POLICY, List.of(), List.of(entryAsObject), GovernancePanelCopy.of("en")));

        var crossDomain = new ObjectGrant(POLICY, new ObjectTarget("other", Kind.PANEL, "panel-1"), Verb.USE, null);
        var forbidden = assertThrows(ResponseStatusException.class,
                () -> policies.revokeEntries(adminCtx, POLICY, List.of(), List.of(crossDomain), GovernancePanelCopy.of("en")));
        assertEquals(HttpStatus.FORBIDDEN, forbidden.getStatusCode());

        var readOnly = assertThrows(ResponseStatusException.class,
                () -> policies.revokeEntries(readOnlyCtx, POLICY, List.of(), List.of(), GovernancePanelCopy.of("en")));
        assertEquals(HttpStatus.FORBIDDEN, readOnly.getStatusCode());
    }

    @Test
    void grantsEntriesAndAcceptedObjectsAtomically() {
        var entry = new ObjectTarget(DOMAIN, Kind.ENTRY, "app-a/approval");
        var panelGrant = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.USE, null);

        policies.grantEntries(adminCtx, POLICY, List.of(entry), List.of(panelGrant), GovernancePanelCopy.of("en"));

        verify(store).grantObject(new ObjectGrant(POLICY, entry, Verb.ENTER, null));
        verify(store).grantObject(panelGrant);
    }

    @Test
    void grantsDomainWideUseForPublishedMetricAndRejectsUnsupportedKinds() {
        when(store.domainPolicy(DOMAIN)).thenReturn(new PolicyRef("domain-role", POLICY, PolicyKind.OBJECT));
        var metric = new ObjectTarget(DOMAIN, Kind.METRIC, "metric-1");

        policies.grantDomainUse(metric);

        verify(store).grantObject(new ObjectGrant(POLICY, metric, Verb.USE, null));

        var action = new ObjectTarget(DOMAIN, Kind.ACTION, "action-1");
        var rejected = assertThrows(ResponseStatusException.class, () -> policies.grantDomainUse(action));
        assertEquals(HttpStatus.BAD_REQUEST, rejected.getStatusCode());
    }
}
