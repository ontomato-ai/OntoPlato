package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.productstorage.GovernedProductOwnership;
import io.ontomato.dataengine.productstorage.GovernedProductOwnership.ProductOwnershipFacts;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

class ObjectPermissionServiceTest {
    private static final String DOMAIN = "domain";
    private static final String DOMAIN_POLICY = "members";
    private static final GovernancePanelCopy COPY = GovernancePanelCopy.of("en");

    private final JdbcAuthorizationStore store = mock(JdbcAuthorizationStore.class);
    private final ActionDao actions = mock(ActionDao.class);
    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final ManagementOperations operations = new ManagementOperations(List.of(new AuthorizationPolicies.Operations()));
    private final AuthorizationService authorization = new AuthorizationService(subjects, store, operations, null, null);
    private final AuthorizationPolicies policies = new AuthorizationPolicies(store, operations, authorization, actions, null);
    private final ObjectPermissionService permissions = new ObjectPermissionService(authorization, policies, store, subjects,
            mock(MemberPrincipalDirectory.class), null, actions, null, null, null, null);
    private final AuthorizationService.SubjectContext manager = new AuthorizationService.SubjectContext(
            new AuthorizationService.VerifiedIdentity(DOMAIN, "owner", AuthorizationService.CredentialLimit.UNRESTRICTED),
            new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true), Map.of(), Set.of(), Set.of());

    @BeforeEach
    void setUp() {
        when(store.effectiveVerb(any(), any())).thenCallRealMethod();
        when(store.domainPolicy(DOMAIN)).thenReturn(new PolicyRef("members-role", DOMAIN_POLICY, PolicyKind.OBJECT));
    }

    @Test
    void inactiveActionKeepsExactGrantsAvailableForEditingAndRemovalWithoutShowingExecution() {
        var action = new Action();
        action.setDomainId(DOMAIN);
        action.setId("unused");
        action.setStatus(Action.STATUS_UNUSED);
        when(actions.queryById(action.getId())).thenReturn(new Object[] { action });

        var target = new ObjectTarget(DOMAIN, Kind.ACTION, action.getId());
        var wildcard = new ObjectTarget(DOMAIN, Kind.ACTION, "*");
        when(store.registeredTarget(target)).thenReturn(true);
        when(store.namedObjectGrants(target)).thenReturn(List.of(
                new NamedObjectGrant(DOMAIN_POLICY, "Members", wildcard, Verb.EXECUTE, GrantScope.ALL),
                new NamedObjectGrant(DOMAIN_POLICY, "Members", target, Verb.EXECUTE, GrantScope.ALL),
                new NamedObjectGrant("selected", "Selected", wildcard, Verb.EXECUTE, GrantScope.ALL),
                new NamedObjectGrant("selected", "Selected", target, Verb.EXECUTE, GrantScope.ALL)));

        var input = new ObjectPermissionService.DetailTargetInput(Kind.ACTION, target.id(), null, null, null);
        var detail = permissions.detail(manager, input, COPY);
        assertFalse(detail.domainWide().enabled());
        assertNull(detail.domainWide().scopes());
        assertTrue(detail.domainWide().grantSources().stream().anyMatch(source -> !source.readOnly()));
        assertTrue(detail.canManage());
        var policy = detail.policies().getFirst();
        assertFalse(policy.execute());
        assertNull(policy.scopes());
        assertTrue(policy.grantSources().stream().anyMatch(source -> !source.readOnly() && source.targetKey().equals(target.id())));

        permissions.change(manager, new ObjectPermissionService.ChangeInput(Kind.ACTION, target.id(),
                "setPolicyGrant", policy.policyId(), null, null, null, null, true), COPY);
        permissions.change(manager, new ObjectPermissionService.ChangeInput(Kind.ACTION, target.id(),
                "removePolicyGrant", policy.policyId(), null, null, null, null, null), COPY);
        permissions.change(manager, new ObjectPermissionService.ChangeInput(Kind.ACTION, target.id(),
                "setDomainWide", null, null, false, null, null, null), COPY);
        verify(store).replaceActionEdit(policy.policyId(), target, true);
        verify(store).removeActionPolicyGrants(policy.policyId(), target);
        verify(store).replaceActionExecute(DOMAIN_POLICY, target, List.of());

        action.setStatus(Action.STATUS_PUBLISHED);
        when(store.isPublishedAction(target)).thenReturn(true);
        var published = permissions.detail(manager, input, COPY);
        assertTrue(published.domainWide().enabled());
        assertEquals(List.of(GrantScope.ALL), published.domainWide().scopes());
        assertTrue(published.policies().getFirst().execute());
    }

    @Test
    void marketPanelAuthorShowsUseInDetailAndSummary() {
        var target = new ObjectTarget(DOMAIN, Kind.PANEL, "installed-panel");
        var ownership = mock(GovernedProductOwnership.class);
        ReflectionTestUtils.setField(permissions, "productOwnership", ownership);
        when(ownership.find(DOMAIN, Kind.PANEL, target.id())).thenReturn(Optional.of(new ProductOwnershipFacts(
                target.id(), "Installed Panel", "owner", List.of(), List.of(), null, false, true, DefinitionState.PUBLISHED)));
        when(store.storedOwnerFacts(target)).thenReturn(new OwnerFacts("owner", DefinitionState.PUBLISHED));
        when(store.deniesRequestedVerb(target, Verb.EDIT)).thenReturn(true);

        var detail = permissions.detail(manager,
                new ObjectPermissionService.DetailTargetInput(Kind.PANEL, target.id(), null, null, null), COPY);
        var summary = permissions.summaries(manager, List.of(
                new ObjectPermissionService.SummaryTargetInput(Kind.PANEL, target.id(), null, null)), COPY).getFirst();
        assertFalse(detail.authorRow().canEditCoauthors());
        assertEquals("USE", summary.myPermission().level());
        assertEquals(summary.myPermission().levelLabel(), detail.authorRow().levelLabel());
    }
}
