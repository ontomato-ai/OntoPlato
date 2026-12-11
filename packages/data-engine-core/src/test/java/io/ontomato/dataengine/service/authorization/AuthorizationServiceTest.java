package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.ExecutionTarget;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class AuthorizationServiceTest {
    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final JdbcAuthorizationStore store = mock(JdbcAuthorizationStore.class);
    private final MemberCapabilityGrantLookup workflow = mock(MemberCapabilityGrantLookup.class);
    private final ManagementOperations operations = new ManagementOperations(List.of(
            new AuthorizationPolicies.Operations(),
            () -> List.of(
                    new ManagementOperations.Operation("records.audit.read", "Read audit logs",
                            ManagementOperations.Access.READ),
                    new ManagementOperations.Operation("production-environment.publish", "Publish to production",
                            ManagementOperations.Access.CHANGE),
                    new ManagementOperations.Operation("test-environment.publish", "Publish to test",
                            ManagementOperations.Access.CHANGE))));
    private final AuthorizationService authorization = new AuthorizationService(subjects, store,
            operations, workflow, mock(UserPermissionSvc.class));
    private final ObjectTarget action = new ObjectTarget("domain", Kind.ACTION, "approve");
    private final OwnerFacts published = new OwnerFacts("someone-else", DefinitionState.PUBLISHED);

    @BeforeEach
    void roles() {
        when(subjects.resolveRoles("domain", "user")).thenReturn(
                new RoleResolution(Set.of("role"), Set.of("role"), List.of(), Set.of(), Map.of(), true));
        when(store.policies("domain", Set.of("role"))).thenReturn(List.of(new PolicyRef("role", "policy", PolicyKind.OBJECT)));
    }

    @Test
    void authorsCanEditAndTestButNeedAnExplicitLiveGrant() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var author = new OwnerFacts("original-author", DefinitionState.PUBLISHED, List.of("user"));
        assertTrue(authorization.decide(ctx, new ObjectAccess(action, Verb.EDIT, author)).allowed());
        assertFalse(authorization.decideAction(ctx, new Action(action, new Standalone(), ExecutionTarget.LIVE, author)).decision().allowed());
        var sandbox = new ExecutionTarget("context", "sandbox", List.of("Ticket"), 1000L);
        assertTrue(authorization.decideAction(ctx, new Action(action, new Standalone(), sandbox, author)).decision().allowed());
        var restricted = authorization.resolveSubject(new VerifiedIdentity("domain", "user", request -> !(request instanceof Action)));
        assertFalse(authorization.decideAction(restricted, new Action(action, new Standalone(), sandbox, author)).decision().allowed());
    }

    @Test
    void managementGroupsDecideByGroupAndAccessLevelAndDoNotCrossGrant() {
        var actor = new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED);
        var admin = authorization.resolveSubject(actor);
        assertTrue(authorization.decide(admin, new Management(AuthorizationPolicies.READ)).allowed());
        assertTrue(authorization.decide(admin, new Management(AuthorizationPolicies.CHANGE)).allowed());

        when(subjects.resolveRoles("domain", "user")).thenReturn(
                new RoleResolution(Set.of("role"), Set.of("role"), List.of(), Set.of(), Map.of(), false));
        when(store.policies("domain", Set.of("role"))).thenReturn(
                List.of(new PolicyRef("role", "operations", PolicyKind.MANAGEMENT)));
        when(store.managementGroups("domain", Set.of("operations"))).thenReturn(
                Map.of("authorization", ManagementOperations.Access.READ));

        var reader = authorization.resolveSubject(actor);
        assertTrue(authorization.decide(reader, new Management(AuthorizationPolicies.READ)).allowed());
        assertFalse(authorization.decide(reader, new Management(AuthorizationPolicies.CHANGE)).allowed());
        assertFalse(authorization.decide(reader, new Management("records.audit.read")).allowed());

        // CHANGE on a mixed group also satisfies READ in the same group, without granting other groups.
        when(store.managementGroups("domain", Set.of("operations"))).thenReturn(
                Map.of(
                        "authorization", ManagementOperations.Access.CHANGE,
                        "records", ManagementOperations.Access.READ,
                        "test-environment", ManagementOperations.Access.CHANGE));

        var editor = authorization.resolveSubject(actor);
        assertTrue(authorization.decide(editor, new Management(AuthorizationPolicies.READ)).allowed());
        assertTrue(authorization.decide(editor, new Management(AuthorizationPolicies.CHANGE)).allowed());
        assertTrue(authorization.decide(editor, new Management("records.audit.read")).allowed());
        assertTrue(authorization.decide(editor, new Management("test-environment.publish")).allowed());
        assertFalse(authorization.decide(editor, new Management("production-environment.publish")).allowed());
    }

    @Test
    void policiesDoNotOpenAnotherAuthorsDraftOrMakeTheUserAWorkflowActor() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var scope = new GrantScope(GrantScope.Kind.assigned_to_self, "Ticket", "assignee");
        when(store.objectGrants(action, Verb.EXECUTE, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", action, Verb.EXECUTE, scope)));

        var standalone = authorization.decideAction(ctx, new Action(action, new Standalone(), ExecutionTarget.LIVE, published));
        assertTrue(standalone.decision().allowed());
        assertEquals(List.of(new MemberCapabilityGrantLookup.Match("Ticket", "assignee", List.of("user"))),
                standalone.admission().matches());
        var draft = new OwnerFacts("someone-else", DefinitionState.DRAFT);
        assertFalse(authorization.decideAction(ctx, new Action(action, new Standalone(), ExecutionTarget.LIVE, draft)).decision().allowed());

        when(workflow.stepAdmissions("user", "domain", "review", 2)).thenReturn(Map.of());
        assertFalse(authorization.decideAction(ctx,
                new Action(action, new WorkflowStep("review", 2, 1, "run", null, null), ExecutionTarget.LIVE, published)).decision().allowed());
    }

    @Test
    void scopeAlternativesKeepEachGrantPairedWithTheRootsOfItsMatchingRole() {
        var roles = Set.of("direct", "assigned", "without-root");
        when(subjects.resolveRoles("domain", "user")).thenReturn(new RoleResolution(
                roles, Set.of("direct"), List.of(), Set.of("membership"),
                Map.of("assigned", Set.of("position"), "direct", Set.of("organization-grant")), false));
        when(store.policies("domain", roles)).thenReturn(roles.stream()
                .map(role -> new PolicyRef(role, "policy", PolicyKind.OBJECT)).toList());
        when(subjects.organizationCodes("domain", Set.of("membership", "organization-grant"), GrantScope.Kind.self_descendants))
                .thenReturn(List.of("under-direct"));
        when(subjects.organizationCodes("domain", Set.of("position"), GrantScope.Kind.self_descendants))
                .thenReturn(List.of("under-position"));
        when(store.objectGrants(action, Verb.EXECUTE, Set.of("policy"))).thenReturn(List.of(
                new ObjectGrant("policy", action, Verb.EXECUTE,
                        new GrantScope(GrantScope.Kind.self_descendants, "Ticket", "organization")),
                new ObjectGrant("policy", action, Verb.EXECUTE,
                        new GrantScope(GrantScope.Kind.assigned_to_self, "Other", "assignee"))));

        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var admission = authorization.decideAction(ctx,
                new Action(action, new Standalone(), ExecutionTarget.LIVE, published)).admission();
        assertEquals(Set.of(
                new MemberCapabilityGrantLookup.Match("Ticket", "organization", List.of("under-direct")),
                new MemberCapabilityGrantLookup.Match("Ticket", "organization", List.of("under-position")),
                new MemberCapabilityGrantLookup.Match("Other", "assignee", List.of("user"))), Set.copyOf(admission.matches()));
        var condition = admission.restrict("Ticket", com.alibaba.fastjson2.JSONObject.of("field", "id", "operator", "=", "value", "T1"));
        assertTrue(condition.toJSONString().contains("under-direct"));
        assertTrue(condition.toJSONString().contains("under-position"));
        assertFalse(condition.toJSONString().contains("assignee"));
        verify(subjects, never()).organizationCodes(eq("domain"), eq(Set.of()), any());
    }

    @Test
    void publishedRangesKeepEditionFactsAndTheSameVerbSpecificAuthorAndPolicyAdmission() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var use = new ObjectTarget("domain", Kind.PROJECTION, "use");
        var edit = new ObjectTarget("domain", Kind.PROJECTION, "edit");
        var author = new OwnerFacts("user", DefinitionState.PUBLISHED);
        var verbs = Set.of(Verb.USE, Verb.EDIT);
        when(store.objectKeysByVerb("domain", Kind.PROJECTION, verbs, Set.of("policy")))
                .thenReturn(Map.of(Verb.USE, Set.of(use.id()), Verb.EDIT, Set.of(edit.id())));
        when(store.objectGrantsForVerbs(use, Set.of(Verb.USE, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", use, Verb.USE, null)));
        when(store.objectGrantsForVerbs(edit, Set.of(Verb.USE, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", edit, Verb.EDIT, null)));
        when(store.objectGrants(edit, Verb.EDIT, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", edit, Verb.EDIT, null)));

        var ranges = authorization.readObjectRanges(ctx, Kind.PROJECTION, verbs);
        // EDIT satisfies USE on read through ladder expansion.
        assertEquals(new ObjectVisibilityRange(true, "user", Set.of("use", "edit"), false), ranges.get(Verb.USE));
        assertEquals(new ObjectVisibilityRange(false, "user", Set.of("edit"), false), ranges.get(Verb.EDIT));
        verify(store).objectKeysByVerb("domain", Kind.PROJECTION, verbs, Set.of("policy"));
        verify(store, never()).objectGrants(any(), any(), any());
        assertTrue(authorization.decide(ctx, new ObjectAccess(use, Verb.USE, published)).allowed());
        assertTrue(authorization.decide(ctx, new ObjectAccess(edit, Verb.USE, published)).allowed());
        assertTrue(authorization.decide(ctx, new ObjectAccess(edit, Verb.EDIT, published)).allowed());
        assertTrue(authorization.decide(ctx, new ObjectAccess(edit, Verb.USE, author)).allowed());
        assertFalse(authorization.decide(ctx, new ObjectAccess(new ObjectTarget("domain", Kind.PROJECTION,
                "builtin-product-id-is-not-owner-proof"), Verb.USE, published)).allowed());
        assertFalse(authorization.decide(ctx, new ObjectAccess(new ObjectTarget("another", Kind.PROJECTION,
                use.id()), Verb.USE, author)).allowed());
    }

    @Test
    void aSingleObjectCredentialDoesNotAuthorizeAnyPublishedRange() {
        var target = new ObjectTarget("domain", Kind.PANEL, "panel");
        var point = new ObjectAccess(target, Verb.USE, new OwnerFacts("user", DefinitionState.PUBLISHED));
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", point::equals));

        assertTrue(authorization.decide(ctx, point).allowed());
        assertEquals(Map.of(Verb.USE, new ObjectVisibilityRange(false, null, Set.of(), false)),
                authorization.readObjectRanges(ctx, Kind.PANEL, Set.of(Verb.USE)));
        verify(store, never()).objectKeysByVerb(any(), any(), any(), any());
    }

    @Test
    void agentsExpandTierLadderOnReadWhileCredentialLimitsCheckRequestedVerb() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var agent = new ObjectTarget("domain", Kind.AGENT, "agent");
        var access = new ObjectAccess(agent, Verb.USE, published);
        assertFalse(authorization.decide(ctx, access).allowed());
        when(store.objectGrantsForVerbs(agent, Set.of(Verb.USE, Verb.VIEW, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", agent, Verb.USE, null)));
        assertTrue(authorization.decide(ctx, access).allowed());
        var view = new ObjectAccess(agent, Verb.VIEW, published);
        assertFalse(authorization.decide(ctx, view).allowed());

        // Single stored EDIT satisfies USE and VIEW through ladder expansion.
        when(store.objectGrantsForVerbs(agent, Set.of(Verb.VIEW, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", agent, Verb.EDIT, null)));
        assertTrue(authorization.decide(ctx, view).allowed());

        // Credential limit checks requested verb (EDIT denied even if USE is allowed).
        var useOnlyCredential = authorization.resolveSubject(new VerifiedIdentity("domain", "user",
                request -> !(request instanceof ObjectAccess oa) || oa.verb() == Verb.USE));
        assertTrue(authorization.decide(useOnlyCredential, access).allowed());
        assertFalse(authorization.decide(useOnlyCredential, view).allowed());
    }

    @Test
    void derivedReadVerbViewIsSatisfiedByAnyValidTierAcrossNonAgentKindsAndChecksActionScope() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));

        var metric = new ObjectTarget("domain", Kind.METRIC, "m1");
        when(store.objectGrantsForVerbs(metric, Set.of(Verb.USE, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", metric, Verb.USE, null)));
        assertTrue(authorization.decide(ctx, new ObjectAccess(metric, Verb.VIEW, published)).allowed());

        var trigger = new ObjectTarget("domain", Kind.TRIGGER, "t1");
        when(store.objectGrantsForVerbs(trigger, Set.of(Verb.USE, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of());
        assertFalse(authorization.decide(ctx, new ObjectAccess(trigger, Verb.VIEW, published)).allowed());

        var workflow = new ObjectTarget("domain", Kind.WORKFLOW, "wf1");
        when(store.objectGrants(workflow, Verb.EDIT, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", workflow, Verb.EDIT, null)));
        assertTrue(authorization.decide(ctx, new ObjectAccess(workflow, Verb.VIEW, published)).allowed());

        // Action VIEW respects org-scope applicability for EXECUTE and also passes for EDIT.
        var action = new ObjectTarget("domain", Kind.ACTION, "act1");
        var orgScope = new GrantScope(GrantScope.Kind.self_organization, "Order", "dept");
        when(store.objectGrants(action, Verb.EDIT, Set.of("policy"))).thenReturn(List.of());
        when(store.objectGrants(action, Verb.EXECUTE, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", action, Verb.EXECUTE, orgScope)));
        when(store.objectGrantsForVerbs(action, Set.of(Verb.EXECUTE, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", action, Verb.EXECUTE, orgScope)));
        assertFalse(authorization.decide(ctx, new ObjectAccess(action, Verb.VIEW, published)).allowed());

        var allScope = new GrantScope(GrantScope.Kind.all, null, null);
        when(store.objectGrants(action, Verb.EXECUTE, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", action, Verb.EXECUTE, allScope)));
        assertTrue(authorization.decide(ctx, new ObjectAccess(action, Verb.VIEW, published)).allowed());
    }

    @Test
    void objectVisibilityRangeAdmitsBuiltinByFixedFlagAndDomainObjectsByAllGrantOrAuthor() {
        var restricted = new ObjectVisibilityRange(false, "author-1", Set.of("granted-1"), false);
        assertFalse(restricted.admits(true, "builtin-product-any", null));
        assertFalse(restricted.admits(true, "granted-1", "author-1"));
        assertTrue(restricted.admits(false, "granted-1", "other"));
        assertTrue(restricted.admits(false, "unlisted", "author-1"));
        assertFalse(restricted.admits(false, "unlisted", "other"));
        assertFalse(restricted.admits(false, "unlisted", null));

        var fixedOnly = new ObjectVisibilityRange(true, null, Set.of(), false);
        assertTrue(fixedOnly.admits(true, "builtin-product-any", null));
        assertFalse(fixedOnly.admits(false, "domain-1", null));

        var allDomain = new ObjectVisibilityRange(false, null, Set.of(), true);
        assertFalse(allDomain.admits(true, "builtin-product-any", null));
        assertTrue(allDomain.admits(false, "any-domain-object", "other"));
    }
}
