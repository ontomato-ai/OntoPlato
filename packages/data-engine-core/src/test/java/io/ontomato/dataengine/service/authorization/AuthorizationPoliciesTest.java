package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.workflow.GrantScope;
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
    private final ManagementOperations operations = new ManagementOperations(List.of(
            new AuthorizationPolicies.Operations(),
            () -> List.of(
                    new ManagementOperations.Operation("members.api-keys.revoke", "Revoke a member's API keys",
                            ManagementOperations.Access.CHANGE, "member-api-keys"),
                    new ManagementOperations.Operation("mcp.services.list", "List MCP services",
                            ManagementOperations.Access.READ),
                    new ManagementOperations.Operation("production-environment.publish", "Publish production",
                            ManagementOperations.Access.CHANGE))));
    private final AuthorizationService authorization = new AuthorizationService(
            subjects, store, operations, mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
    private final AuthorizationPolicies policies = new AuthorizationPolicies(store, operations, authorization, actions, admin);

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
        when(store.managementOperations(DOMAIN, Set.of("mgmt-read")))
                .thenReturn(Set.of(AuthorizationPolicies.READ));
        readOnlyCtx = authorization.resolveSubject(viewerIdentity);
    }

    @Test
    void firstOpeningWithoutGovernanceChangeGrantsNeitherTheEntryNorDependencies() {
        var fixture = openingCandidates();
        var failure = assertThrows(ResponseStatusException.class,
                () -> policies.grantInitialEntries(readOnlyCtx, Set.of(fixture.entry().id()), fixture.candidates()));
        assertEquals(HttpStatus.FORBIDDEN, failure.getStatusCode());
        verify(store, never()).grantObject(any());
    }

    @Test
    void firstOpeningWithGovernanceChangeGrantsTheSameTree() {
        var fixture = openingCandidates();
        when(store.managementOperations(DOMAIN, readOnlyCtx.managementPolicyIds()))
                .thenReturn(Set.of(AuthorizationPolicies.CHANGE));
        var receipt = policies.grantInitialEntries(readOnlyCtx, Set.of(fixture.entry().id()), fixture.candidates());

        assertEquals(List.of("Runs the report", "Borrowed metric"), receipt.granted());
        assertTrue(receipt.notGranted().isEmpty());
        verify(store).grantObject(new ObjectGrant(POLICY, fixture.entry(), Verb.ENTER, null));
        verify(store).grantObject(fixture.action());
        verify(store).grantObject(fixture.metric());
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
        var metricId = "shared-metric";
        var scope = new GrantScope(GrantScope.Kind.all, null, null);
        var candidates = List.of(new AuthorizationPolicies.EntryContentCandidates(entry.id(), List.of(
                new AuthorizationPolicies.EntryContentFact(Kind.ACTION, action.getId(), Verb.EXECUTE, scope, null, "Runs the report"),
                new AuthorizationPolicies.EntryContentFact(Kind.METRIC, metricId, Verb.USE, null, null, "Borrowed metric"))));
        return new OpeningFixture(entry,
                new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ACTION, action.getId()), Verb.EXECUTE, scope),
                new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.METRIC, metricId), Verb.USE, null), candidates);
    }

    @Test
    void replacesManagementOperationsAsAnExactSet() {
        when(store.managementOperations(DOMAIN, Set.of(POLICY))).thenReturn(Set.of(AuthorizationPolicies.READ));
        policies.replaceManagementOperations(adminCtx, POLICY, List.of(AuthorizationPolicies.CHANGE));
        verify(store).revokeManagementOperation(DOMAIN, POLICY, AuthorizationPolicies.READ);
        verify(store).grantManagementOperation(DOMAIN, POLICY, AuthorizationPolicies.CHANGE);
        assertThrows(ResponseStatusException.class, () -> policies.replaceManagementOperations(adminCtx, POLICY,
                List.of("unknown.operation")));
        policies.replaceManagementOperations(adminCtx, POLICY, List.of(AuthorizationPolicies.READ, AuthorizationPolicies.READ));
        verify(store, never()).grantManagementOperation(DOMAIN, POLICY, AuthorizationPolicies.READ);
    }

    @Test
    void rejectsEditGrantsOnBuiltins() {
        var target = new ObjectTarget(DOMAIN, Kind.PANEL, "builtin-product-frame");
        assertThrows(ResponseStatusException.class,
                () -> policies.grantObject(adminCtx, new ObjectGrant(POLICY, target, Verb.EDIT, null)));
        verify(store, never()).grantObject(any());
    }

    @Test
    void replacesObjectGrantsValidatingActionScopes() {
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
        var scopedAction = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ACTION, "approve"), Verb.EXECUTE,
                new GrantScope(GrantScope.Kind.assigned_to_self, "Ticket", "assignee"));

        when(store.registeredTarget(newEntry.target())).thenReturn(true);
        when(store.registeredTarget(agentView.target())).thenReturn(true);
        policies.replaceObjectGrants(adminCtx, POLICY, List.of(keptAgentUse, newEntry, agentView, scopedAction));

        // Ladder normalization keeps only the highest explicit tier (VIEW) for agent-1, revoking the lower USE.
        verify(store).revokeObject(oldEntry);
        verify(store).revokeObject(keptAgentUse);
        verify(store, never()).grantObject(keptAgentUse);
        verify(store).grantObject(newEntry);
        verify(store).grantObject(agentView);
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
    void grantsEntriesAndAcceptedObjectsAtomically() {
        var entry = new ObjectTarget(DOMAIN, Kind.ENTRY, "app-a/approval");
        var panelGrant = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.USE, null);

        when(store.registeredTarget(entry)).thenReturn(true);
        when(store.registeredTarget(panelGrant.target())).thenReturn(true);
        policies.grantEntries(adminCtx, POLICY, List.of(entry), List.of(panelGrant), GovernancePanelCopy.of("en"));

        verify(store).grantObject(new ObjectGrant(POLICY, entry, Verb.ENTER, null));
        verify(store).grantObject(panelGrant);
    }

    @Test
    void directWritesCannotPromoteStaleTargetsOrGrantScopedActionWildcards() {
        var stale = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.WRITE_FUNCTION, "missing"), Verb.EDIT, null);
        var wrongDirection = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.WRITE_FUNCTION, "reader"), Verb.EDIT, null);
        when(store.policyObjectGrants(DOMAIN, POLICY)).thenReturn(List.of(stale));
        policies.replaceObjectGrants(adminCtx, POLICY, List.of(stale));
        assertThrows(AuthorizationPolicies.InvalidGrantTarget.class, () -> policies.grantObject(adminCtx, wrongDirection));
        assertThrows(AuthorizationPolicies.InvalidGrantTarget.class,
                () -> policies.applyObjectGrantChanges(adminCtx, POLICY, Set.of(stale), List.of(wrongDirection)));

        var scoped = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ACTION, "*"), Verb.EXECUTE,
                new GrantScope(GrantScope.Kind.assigned_to_self, "Ticket", "assignee"));
        var glob = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-*"), Verb.USE, null);
        assertThrows(ResponseStatusException.class, () -> policies.grantObject(adminCtx, scoped));
        assertThrows(ResponseStatusException.class, () -> policies.grantObject(adminCtx, glob));
        verify(store, never()).grantObject(any());
        verify(store, never()).replaceObjectLevel(any(), any(), any());

        policies.replaceObjectGrants(adminCtx, POLICY, List.of());
        verify(store).revokeObject(stale);
    }

    @Test
    void onlyApplicationEntriesCanMatchEntryWildcards() {
        var global = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ENTRY, "*"), Verb.ENTER, null);
        var perApp = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ENTRY, "app/*"), Verb.ENTER, null);
        var valid = new ObjectTarget(DOMAIN, Kind.ENTRY, "app/future");
        var detail = new ObjectTarget(DOMAIN, Kind.ENTRY, "object-detail:Customer");
        assertTrue(AuthorizationWildcards.matches(valid, global));
        assertTrue(AuthorizationWildcards.matches(valid, perApp));
        assertFalse(AuthorizationWildcards.matches(detail, global));
        assertFalse(AuthorizationWildcards.matches(detail, perApp));
        assertThrows(ResponseStatusException.class, () -> policies.grantObject(adminCtx,
                new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ENTRY, "object-detail/*"), Verb.ENTER, null)));
        assertThrows(AuthorizationPolicies.InvalidGrantTarget.class, () -> policies.grantObject(adminCtx, perApp));
        when(store.registeredTarget(new ObjectTarget(DOMAIN, Kind.APPLICATION, "app"))).thenReturn(true);
        policies.grantObject(adminCtx, perApp);
        verify(store).grantObject(perApp);
    }

    @Test
    void wildcardCannotApplyDependencyGrantsToADeletedEntry() {
        var globalEntry = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.ENTRY, "*"), Verb.ENTER, null);
        when(store.policyObjectGrants(DOMAIN, POLICY)).thenReturn(List.of(globalEntry));
        var deleted = new ObjectTarget(DOMAIN, Kind.ENTRY, "app/deleted");
        when(store.registeredTarget(deleted)).thenReturn(false);
        var dependent = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PANEL, "panel"), Verb.USE, null);

        assertThrows(AuthorizationPolicies.InvalidGrantTarget.class, () -> policies.grantEntries(adminCtx, POLICY,
                List.of(), List.of(dependent), deleted.id(), GovernancePanelCopy.of("en")));
        verify(store, never()).grantObject(any());
    }

    @Test
    void fillGapRejectsWhenEntryIsNotGrantedOnPolicy() {
        when(store.policyObjectGrants(DOMAIN, POLICY)).thenReturn(List.of());
        var panelGrant = new ObjectGrant(POLICY, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.USE, null);

        var ex = assertThrows(ResponseStatusException.class, () ->
                policies.grantEntries(adminCtx, POLICY, List.of(), List.of(panelGrant), "app-a/approval", GovernancePanelCopy.of("en")));

        assertEquals(HttpStatus.BAD_REQUEST, ex.getStatusCode());
        verify(store, never()).grantObject(any());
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
