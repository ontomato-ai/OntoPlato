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
    private final UserPermissionSvc data = mock(UserPermissionSvc.class);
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
            operations, workflow, data);
    private final ObjectTarget action = new ObjectTarget("domain", Kind.ACTION, "approve");
    private final OwnerFacts published = new OwnerFacts("someone-else", DefinitionState.PUBLISHED);

    @BeforeEach
    void roles() {
        when(subjects.resolveRoles("domain", "user")).thenReturn(
                new RoleResolution(Set.of("role"), Set.of("role"), List.of(), Set.of(), Map.of(), true));
        when(store.policies("domain", Set.of("role"))).thenReturn(List.of(new PolicyRef("role", "policy", PolicyKind.OBJECT)));
        when(store.isPublishedAction(any())).thenReturn(true);
        when(store.registeredTarget(any())).thenReturn(true);
        when(store.deniesRequestedVerb(any(), any())).thenAnswer(call -> {
            ObjectTarget target = call.getArgument(0);
            return call.getArgument(1) == Verb.EDIT && AuthorizationPolicies.builtinProduct(target.kind(), target.id());
        });
    }

    @Test
    void managementWildcardRequiresARegisteredOperationAndADomainCredential() {
        var role = new RoleResolution(Set.of("operator"), Set.of("operator"), List.of(), Set.of(), Map.of(), false);
        var ordinary = new SubjectContext(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED),
                role, Map.of(), Set.of(), Set.of("wildcard"));
        var limited = new SubjectContext(new VerifiedIdentity("domain", "user", request -> false),
                role, Map.of(), Set.of(), Set.of("wildcard"));
        var domainless = new SubjectContext(new VerifiedIdentity(null, "user", CredentialLimit.UNRESTRICTED),
                role, Map.of(), Set.of(), Set.of("wildcard"));
        when(store.managementOperations("domain", Set.of("wildcard"))).thenReturn(Set.of("*"));

        var registered = new Management("records.audit.read");
        assertTrue(authorization.decide(ordinary, registered).allowed());
        assertFalse(ordinary.roles().administrator());
        assertEquals("CREDENTIAL_SCOPE", authorization.decide(limited, registered).code());
        assertFalse(authorization.decide(domainless, registered).allowed());
        assertThrows(IllegalArgumentException.class, () -> authorization.decide(ordinary, new Management("*")));
        assertThrows(IllegalArgumentException.class, () -> authorization.decide(ordinary, new Management("unregistered")));
        var other = new ObjectTarget("other", Kind.PANEL, "same-id");
        assertEquals("DOMAIN_MISMATCH", authorization.decide(ordinary, new ObjectAccess(other, Verb.EDIT, published)).code());
    }

    @Test
    void privatePersonalOwnerFactsOverrideWildcardAdministratorAndCoauthor() {
        var target = new ObjectTarget("domain", Kind.PANEL, "personal-panel");
        var stored = new OwnerFacts("owner", DefinitionState.PUBLISHED, List.of("user"), true);
        when(store.storedOwnerFacts(target)).thenReturn(stored);
        var request = new ObjectAccess(target, Verb.EDIT, published);
        var admin = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED, true));
        assertFalse(authorization.decide(admin, request).allowed());
        assertEquals(OwnershipAdmission.Result.PRIVATE_PERSONAL,
                OwnershipAdmission.decide("user", Kind.PANEL, Verb.EDIT, stored, false));

        var owner = new SubjectContext(new VerifiedIdentity("domain", "owner", CredentialLimit.UNRESTRICTED, true),
                admin.roles(), Map.of(), Set.of("policy"), Set.of());
        assertTrue(authorization.decide(owner, request).allowed());
        var apiKey = new SubjectContext(new VerifiedIdentity("domain", "owner", CredentialLimit.UNRESTRICTED),
                admin.roles(), Map.of(), Set.of("policy"), Set.of());
        assertFalse(authorization.decide(apiKey, request).allowed());
        var limited = new SubjectContext(new VerifiedIdentity("domain", "owner", ignored -> true, true),
                admin.roles(), Map.of(), Set.of("policy"), Set.of());
        assertFalse(authorization.decide(limited, request).allowed());
        verify(store, never()).objectGrantsForVerbs(any(), anySet(), anySet());
    }

    @Test
    void refusalMetadataUsesOnlyTheRequestedKindAndVerb() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var panel = new ObjectTarget("domain", Kind.PANEL, "hidden-panel");
        var panelRead = new ObjectAccess(panel, Verb.VIEW, published);
        var product = authorization.decide(ctx, panelRead);
        assertEquals("PRODUCT_FORBIDDEN", product.code());
        assertEquals(Map.of("objectKind", "PANEL", "objectKindLabel", "Panel", "verb", "VIEW", "verbLabel", "View"),
                product.params());
        assertEquals(product, authorization.decideObjectWithGrants(ctx, panelRead, List.of()));
        assertEquals("OBJECT_FORBIDDEN", authorization.decide(ctx, new ObjectAccess(panel, Verb.USE, published)).code());

        var entry = authorization.decide(ctx, new Entry(new ObjectTarget("domain", Kind.ENTRY, "hidden-entry"), published));
        assertEquals("ENTRY_FORBIDDEN", entry.code());
        assertEquals(Map.of("objectKind", "ENTRY", "objectKindLabel", "Entry", "verb", "ENTER", "verbLabel", "Enter"),
                entry.params());

        var run = authorization.decide(ctx, new Action(action, new Standalone(), ExecutionTarget.LIVE, published));
        assertEquals("ACTION_NOT_GRANTED", run.code());
        assertEquals(Map.of("objectKind", "ACTION", "objectKindLabel", "Action", "verb", "EXECUTE", "verbLabel", "Execute"),
                run.params());

        var skill = authorization.decide(ctx,
                new ObjectAccess(new ObjectTarget("domain", Kind.SKILL, "hidden-skill"), Verb.VIEW, published));
        assertEquals("OBJECT_FORBIDDEN", skill.code());
        assertEquals(Map.of("objectKind", "SKILL", "objectKindLabel", "Skill", "verb", "VIEW", "verbLabel", "View"),
                skill.params());
    }

    @Test
    void wildcardRangeAndPointDecisionsShareDraftBuiltinAndCredentialGuards() {
        var draft = new OwnerFacts("another-author", DefinitionState.DRAFT);
        var targets = Map.of("panel", published, "draft", draft, "credential-blocked", published,
                "builtin-product-frame", new OwnerFacts(null, DefinitionState.PUBLISHED), "market", published);
        var actor = new VerifiedIdentity("domain", "user", request ->
                !(request instanceof ObjectAccess access) || !"credential-blocked".equals(access.target().id()));
        var ctx = authorization.resolveSubject(actor);
        var wildcard = new ObjectGrant("policy", new ObjectTarget("domain", Kind.PANEL, "*"), Verb.EDIT, null);
        when(store.objectKeysByVerb("domain", Kind.PANEL, Set.of(Verb.EDIT), Set.of("policy")))
                .thenReturn(Map.of(Verb.EDIT, Set.of("*")));
        when(store.publishedObjectFacts("domain", Kind.PANEL)).thenReturn(targets);
        when(store.deniesRequestedVerb(new ObjectTarget("domain", Kind.PANEL, "market"), Verb.EDIT)).thenReturn(true);
        var requests = targets.entrySet().stream().map(entry -> new ObjectAccess(
                new ObjectTarget("domain", Kind.PANEL, entry.getKey()), Verb.EDIT, entry.getValue())).toList();
        for (var request : requests) {
            when(store.objectGrants(request.target(), Verb.EDIT, Set.of("policy"))).thenReturn(List.of(wildcard));
            when(store.registeredTarget(request.target())).thenReturn(true);
        }

        var range = authorization.readObjectRanges(ctx, Kind.PANEL, Set.of(Verb.EDIT)).get(Verb.EDIT);
        assertFalse(range.all());
        assertEquals(Set.of("panel"), range.objectIds());
        var decisions = authorization.decideBatch(ctx, requests);
        for (int i = 0; i < requests.size(); i++) {
            var request = requests.get(i);
            boolean inList = range.admits(request.target().id(), request.ownerFacts().ownerId());
            assertEquals(inList, decisions.get(i).allowed());
            assertEquals(inList, authorization.decideObjectWithGrants(ctx, request, List.of(wildcard)).allowed());
        }
        when(store.objectKeysByVerb("domain", Kind.PANEL, Set.of(Verb.USE, Verb.EDIT), Set.of("policy")))
                .thenReturn(Map.of(Verb.EDIT, Set.of("*")));
        var useRange = authorization.readObjectRanges(ctx, Kind.PANEL, Set.of(Verb.USE)).get(Verb.USE);
        assertEquals(Set.of("panel", "market", "builtin-product-frame"), useRange.objectIds());
        for (String id : List.of("market", "builtin-product-frame")) {
            var target = new ObjectTarget("domain", Kind.PANEL, id);
            when(store.objectGrantsForVerbs(target, Set.of(Verb.USE, Verb.EDIT), Set.of("policy"))).thenReturn(List.of(wildcard));
            var use = new ObjectAccess(target, Verb.USE, targets.get(id));
            assertTrue(authorization.decide(ctx, use).allowed());
            assertTrue(authorization.decideObjectWithGrants(ctx, use, List.of(wildcard)).allowed());
            assertEquals(List.of(wildcard), authorization.effectivePolicySources(ctx, target, Verb.USE));
            assertTrue(authorization.effectivePolicySources(ctx, target, Verb.EDIT).isEmpty());
        }
        var absent = new ObjectTarget("domain", Kind.PANEL, "absent");
        when(store.registeredTarget(absent)).thenReturn(false);
        when(store.objectGrants(absent, Verb.EDIT, Set.of("policy"))).thenReturn(List.of(wildcard));
        assertFalse(authorization.decide(ctx, new ObjectAccess(absent, Verb.EDIT, published)).allowed());
    }

    @Test
    void historicalExactRowsCannotAuthorizeMissingEntriesOrWrongFunctionKinds() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var entry = new ObjectTarget("domain", Kind.ENTRY, "app/deleted");
        var fn = new ObjectTarget("domain", Kind.WRITE_FUNCTION, "read-only-function");
        var entryGrant = new ObjectGrant("policy", entry, Verb.ENTER, null);
        var fnGrant = new ObjectGrant("policy", fn, Verb.EDIT, null);
        when(store.registeredTarget(entry)).thenReturn(false);
        when(store.registeredTarget(fn)).thenReturn(false);
        when(store.objectGrants(entry, Verb.ENTER, Set.of("policy"))).thenReturn(List.of(entryGrant));
        when(store.objectGrants(fn, Verb.EDIT, Set.of("policy"))).thenReturn(List.of(fnGrant));
        var request = new ObjectAccess(fn, Verb.EDIT, published);
        assertTrue(authorization.decideBatch(ctx, List.of(new Entry(entry, null), request)).stream()
                .noneMatch(Decision::allowed));
        assertFalse(authorization.decideObjectWithGrants(ctx, request, List.of(fnGrant)).allowed());
        assertTrue(authorization.effectivePolicySources(ctx, entry, Verb.ENTER).isEmpty());
        assertTrue(authorization.effectivePolicySources(ctx, fn, Verb.EDIT).isEmpty());
    }

    @Test
    void packageMemberMaintenanceUsesEditGrantsWithoutAllowingStandaloneWrites() {
        var subject = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var target = new ObjectTarget("domain", Kind.COMPONENT, "domain-package:charts:Bar");
        when(store.deniesRequestedVerb(target, Verb.EDIT)).thenReturn(true);
        assertFalse(authorization.decidePackageMemberEdit(subject, target, published, null).allowed());

        when(store.objectGrants(target, Verb.EDIT, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", target, Verb.EDIT, null)));
        assertTrue(authorization.decidePackageMemberEdit(subject, target, published, null).allowed());
        assertFalse(authorization.decide(subject, new ObjectAccess(target, Verb.EDIT, published)).allowed());

        when(store.deniesPackageMemberEdit(target, null)).thenReturn(true);
        assertFalse(authorization.decidePackageMemberEdit(subject, target, published, null).allowed());
        assertTrue(authorization.decidePackageMemberEdit(subject, target, published, java.util.UUID.randomUUID()).allowed());
    }

    @Test
    void onlyMatchingServerInstallationCanUseAnEditGrantOnManagedProducts() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var installation = java.util.UUID.randomUUID();
        var foreign = java.util.UUID.randomUUID();
        for (var kind : List.of(Kind.APPLICATION, Kind.PANEL)) {
            var target = new ObjectTarget("domain", kind, "installed");
            var wildcard = new ObjectGrant("policy", new ObjectTarget("domain", kind, "*"), Verb.EDIT, null);
            when(store.deniesRequestedVerb(target, Verb.EDIT)).thenReturn(true);
            when(store.deniesInstallationEdit(target, foreign)).thenReturn(true);
            when(store.storedOwnerFacts(target)).thenReturn(published);
            when(store.objectGrants(target, Verb.EDIT, Set.of("policy"))).thenReturn(List.of(wildcard));

            assertFalse(authorization.decide(ctx, new ObjectAccess(target, Verb.EDIT, published)).allowed());
            assertFalse(authorization.decideEdit(ctx, target, published, foreign).allowed());
            assertTrue(authorization.decideEdit(ctx, target, published, installation).allowed());
        }
    }

    @Test
    void actionEditAndAllDataExecuteWildcardsAreIndependent() {
        var ctx = authorization.resolveSubject(new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED));
        var wildcard = new ObjectTarget("domain", Kind.ACTION, "*");
        when(store.registeredTarget(action)).thenReturn(true);
        when(store.objectGrants(action, Verb.EDIT, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", wildcard, Verb.EDIT, null)));
        var execute = new Action(action, new Standalone(), ExecutionTarget.LIVE, published);
        assertTrue(authorization.decide(ctx, new ObjectAccess(action, Verb.EDIT, published)).allowed());
        assertFalse(authorization.decideAction(ctx, execute).decision().allowed());

        when(store.objectGrants(action, Verb.EDIT, Set.of("policy"))).thenReturn(List.of());
        when(store.objectGrants(action, Verb.EXECUTE, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", wildcard, Verb.EXECUTE, GrantScope.ALL)));
        assertTrue(authorization.decideAction(ctx, execute).admission().unrestricted());
        assertFalse(authorization.decide(ctx, new ObjectAccess(action, Verb.EDIT, published)).allowed());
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
    void managementGrantsAreIndependentAndAdministratorsCanUseAllOperations() {
        var actor = new VerifiedIdentity("domain", "user", CredentialLimit.UNRESTRICTED);
        var admin = authorization.resolveSubject(actor);
        assertTrue(authorization.decide(admin, new Management(AuthorizationPolicies.READ)).allowed());
        assertTrue(authorization.decide(admin, new Management(AuthorizationPolicies.CHANGE)).allowed());

        when(subjects.resolveRoles("domain", "user")).thenReturn(
                new RoleResolution(Set.of("role"), Set.of("role"), List.of(), Set.of(), Map.of(), false));
        when(store.policies("domain", Set.of("role"))).thenReturn(
                List.of(new PolicyRef("role", "operations", PolicyKind.MANAGEMENT)));
        when(store.managementOperations("domain", Set.of("operations"))).thenReturn(
                Set.of(AuthorizationPolicies.READ));

        var reader = authorization.resolveSubject(actor);
        assertTrue(authorization.decide(reader, new Management(AuthorizationPolicies.READ)).allowed());
        assertFalse(authorization.decide(reader, new Management(AuthorizationPolicies.CHANGE)).allowed());
        assertFalse(authorization.decide(reader, new Management("records.audit.read")).allowed());

        when(store.managementOperations("domain", Set.of("operations"))).thenReturn(
                Set.of(AuthorizationPolicies.CHANGE, "records.audit.read", "test-environment.publish"));

        var editor = authorization.resolveSubject(actor);
        assertFalse(authorization.decide(editor, new Management(AuthorizationPolicies.READ)).allowed());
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
                .thenReturn(Map.of(Verb.USE, Set.of(use.id(), "deleted"), Verb.EDIT, Set.of(edit.id())));
        when(store.objectGrantsForVerbs(use, Set.of(Verb.USE, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", use, Verb.USE, null)));
        when(store.objectGrantsForVerbs(edit, Set.of(Verb.USE, Verb.EDIT), Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", edit, Verb.EDIT, null)));
        when(store.objectGrants(edit, Verb.EDIT, Set.of("policy")))
                .thenReturn(List.of(new ObjectGrant("policy", edit, Verb.EDIT, null)));

        when(store.publishedObjectFacts("domain", Kind.PROJECTION)).thenReturn(Map.of(
                "use", published, "edit", published, "owned", author));
        var ranges = authorization.readObjectRanges(ctx, Kind.PROJECTION, verbs);
        // EDIT satisfies USE on read through ladder expansion.
        assertEquals(new ObjectVisibilityRange(null, Set.of("use", "edit", "owned"), false), ranges.get(Verb.USE));
        assertEquals(new ObjectVisibilityRange(null, Set.of("edit", "owned"), false), ranges.get(Verb.EDIT));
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
        assertEquals(Map.of(Verb.USE, new ObjectVisibilityRange(null, Set.of(), false)),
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
    void objectVisibilityRangeAdmitsBuiltinsOnlyWhenTheyHaveAccess() {
        var restricted = new ObjectVisibilityRange("author-1", Set.of("granted-1", "builtin-product-granted"), false);
        assertFalse(restricted.admits("builtin-product-any", null));
        assertTrue(restricted.admits("builtin-product-granted", null));
        assertTrue(restricted.admits("granted-1", "other"));
        assertTrue(restricted.admits("unlisted", "author-1"));
        assertFalse(restricted.admits("unlisted", "other"));
        assertFalse(restricted.admits("unlisted", null));

        var empty = new ObjectVisibilityRange(null, Set.of(), false);
        assertFalse(empty.admits("builtin-product-any", null));
        assertFalse(empty.admits("domain-1", null));

        var allDomain = new ObjectVisibilityRange(null, Set.of(), true);
        assertFalse(allDomain.all());
        assertFalse(allDomain.admits("builtin-product-any", null));
        assertFalse(allDomain.admits("any-domain-object", "other"));
    }

    @Test
    void entryAdmissionHonorsApplicationAuthorsAndCoauthorsWithoutBypassingDomainOrCredentialLimits() {
        var noRoles = new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false);
        for (String userId : List.of("author", "coauthor", "member")) {
            when(subjects.resolveRoles("domain", userId)).thenReturn(noRoles);
        }
        when(store.policies("domain", Set.of())).thenReturn(List.of());
        var entry = new ObjectTarget("domain", Kind.ENTRY, "app-sales/main");
        var authorFacts = new OwnerFacts("author", DefinitionState.PUBLISHED, List.of("coauthor"));
        var authorCtx = authorization.resolveSubject(new VerifiedIdentity("domain", "author", CredentialLimit.UNRESTRICTED));
        var coauthorCtx = authorization.resolveSubject(new VerifiedIdentity("domain", "coauthor", CredentialLimit.UNRESTRICTED));
        var memberCtx = authorization.resolveSubject(new VerifiedIdentity("domain", "member", CredentialLimit.UNRESTRICTED));
        when(store.objectGrants(entry, Verb.ENTER, Set.of())).thenReturn(List.of());

        assertTrue(authorization.decide(authorCtx, new Entry(entry, authorFacts)).allowed());
        assertTrue(authorization.decide(coauthorCtx, new Entry(entry, authorFacts)).allowed());

        var memberDenied = authorization.decide(memberCtx, new Entry(entry, authorFacts));
        assertFalse(memberDenied.allowed());
        assertEquals("ENTRY_FORBIDDEN", memberDenied.code());

        // Removing the coauthor takes effect immediately with no policy change.
        var removedCoauthor = new OwnerFacts("author", DefinitionState.PUBLISHED, List.of());
        assertFalse(authorization.decide(coauthorCtx, new Entry(entry, removedCoauthor)).allowed());

        // Cross-domain and credential limits are still enforced for authors.
        var foreignEntry = new ObjectTarget("other-domain", Kind.ENTRY, "app-sales/main");
        var crossDomain = authorization.decide(authorCtx, new Entry(foreignEntry, authorFacts));
        assertFalse(crossDomain.allowed());
        assertEquals("DOMAIN_MISMATCH", crossDomain.code());

        var limitedAuthor = authorization.resolveSubject(
                new VerifiedIdentity("domain", "author", request -> !(request instanceof Entry)));
        var limited = authorization.decide(limitedAuthor, new Entry(entry, authorFacts));
        assertFalse(limited.allowed());
        assertEquals("CREDENTIAL_SCOPE", limited.code());

        // Built-in entries without owner facts remain policy-only.
        assertFalse(authorization.decide(authorCtx, new Entry(entry, null)).allowed());

        // Entry authorship does not grant non-ENTER verbs on ENTRY targets or widen business data permissions.
        assertFalse(OwnershipAdmission.authorAllowed(Kind.ENTRY, Verb.EDIT, false));
        assertTrue(OwnershipAdmission.authorAllowed(Kind.ENTRY, Verb.ENTER, false));
        var restrictedData = new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission();
        restrictedData.setFullData(false);
        when(data.getDataPermission("author", "domain")).thenReturn(restrictedData);
        var resolvedData = authorization.resolveData(authorCtx, new Data(List.of("Order")));
        assertSame(restrictedData, resolvedData);
        assertFalse(resolvedData.isFullData());
    }
}
