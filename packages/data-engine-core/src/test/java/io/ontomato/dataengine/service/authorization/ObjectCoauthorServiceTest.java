package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.productstorage.GovernedProductOwnership;
import io.ontomato.dataengine.productstorage.GovernedProductOwnership.ProductOwnershipFacts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

class ObjectCoauthorServiceTest {
    private static final String DOMAIN = "d1";

    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final MemberPrincipalDirectory principals = mock(MemberPrincipalDirectory.class);
    private final DomainCoauthorValidator validator = new DomainCoauthorValidator(principals);
    private final ObjectPermissionService objectPermissions = mock(ObjectPermissionService.class);
    private final GovernedProductOwnership productOwnership = mock(GovernedProductOwnership.class);
    private final MarketInstallationStore marketInstallations = mock(MarketInstallationStore.class);
    private final ApplicationCatalog applications = mock(ApplicationCatalog.class);
    private final ActionDao actions = mock(ActionDao.class);
    private final MetricViewDao metrics = mock(MetricViewDao.class);
    private final FunctionDao functions = mock(FunctionDao.class);
    private final WorkflowDao workflows = mock(WorkflowDao.class);
    private final TaskStore triggers = mock(TaskStore.class);
    private final GovernancePanelCopy copy = GovernancePanelCopy.of("en");

    private final ObjectCoauthorService service = new ObjectCoauthorService(
            authorization, validator, objectPermissions, productOwnership, marketInstallations,
            applications, actions, metrics, functions, workflows, triggers);

    private SubjectContext editorCtx;

    @BeforeEach
    void setUp() {
        var identity = new VerifiedIdentity(DOMAIN, "bob", CredentialLimit.UNRESTRICTED);
        editorCtx = new SubjectContext(identity,
                new RoleResolution(Set.of("r1"), Set.of("r1"), List.of(), Set.of(), Map.of(), false),
                Map.of(), Set.of(), Set.of());
        when(objectPermissions.authorRowFor(any(), any(), anyString(), any()))
                .thenReturn(new ObjectPermissionService.AuthorRow(List.of(), "Edit", 0));
    }

    @Test
    void nonCreatorEditorCanUpdatePublishedActionCoauthorsWithoutPolicyChangePermission() {
        var action = new Action();
        action.setId("act-1");
        action.setDomainId(DOMAIN);
        action.setOrigin(Action.ORIGIN_USER);
        action.setStatus(Action.STATUS_PUBLISHED);
        action.setCreatedBy("alice");
        action.setCoauthorIds(List.of("bob"));
        when(actions.queryById("act-1")).thenReturn(new Object[]{action});
        when(authorization.decide(editorCtx, ObjectSave.request(Kind.ACTION))).thenReturn(Decision.ALLOWED);
        when(authorization.decide(editorCtx, new ObjectAccess(
                new ObjectTarget(DOMAIN, Kind.ACTION, "act-1"), Verb.EDIT,
                new OwnerFacts("alice", DefinitionState.PUBLISHED, List.of("bob")))))
                .thenReturn(Decision.ALLOWED);
        when(principals.activePrincipalIds(DOMAIN, List.of("carol"))).thenReturn(Set.of("carol"));

        var result = service.update(editorCtx,
                new ObjectCoauthorService.UpdateInput(Kind.ACTION, "act-1", List.of("alice", "bob", "carol", "bob")),
                copy);

        // Creator alice is immutable and never duplicated into coauthorIds.
        assertEquals(List.of("bob", "carol"), result.coauthorIds());
        verify(actions).updateCoauthors("act-1", DOMAIN, List.of("bob", "carol"));
        verify(authorization, never()).decide(any(), eq(new Management(AuthorizationPolicies.CHANGE)));
    }

    @Test
    void rejectsInactiveOrCrossDomainCoauthorMember() {
        var wf = new Workflow();
        wf.setId("wf-1");
        wf.setDomainId(DOMAIN);
        wf.setStatus(Workflow.STATUS_ACTIVE);
        wf.setCreatedBy("bob");
        wf.setCoauthorIds(List.of());
        when(workflows.queryByIdForUpdate("wf-1", DOMAIN)).thenReturn(wf);
        when(authorization.decide(eq(editorCtx), any())).thenReturn(Decision.ALLOWED);
        when(principals.activePrincipalIds(DOMAIN, List.of("outsider"))).thenReturn(Set.of());

        var ex = assertThrows(ResponseStatusException.class, () -> service.update(editorCtx,
                new ObjectCoauthorService.UpdateInput(Kind.WORKFLOW, "wf-1", List.of("outsider")), copy));
        assertEquals(400, ex.getStatusCode().value());
        verify(workflows, never()).updateCoauthors(anyString(), anyString(), any());
    }

    @Test
    void rejectsReadOnlyBuiltinOrMarketManagedProducts() {
        when(productOwnership.find(DOMAIN, Kind.PANEL, "builtin-product-home"))
                .thenReturn(Optional.of(new ProductOwnershipFacts("builtin-product-home", "Home", null,
                        List.of(), List.of(), null, true, true, DefinitionState.PUBLISHED)));
        assertEquals(403, assertThrows(ResponseStatusException.class, () -> service.update(editorCtx,
                new ObjectCoauthorService.UpdateInput(Kind.PANEL, "builtin-product-home", List.of("carol")), copy))
                .getStatusCode().value());

        var marketApp = JSONObject.of("id", "app-mkt", "domainId", DOMAIN, "ownerUserId", "bob", "coauthorIds", List.of());
        when(applications.find("app-mkt")).thenReturn(Optional.of(marketApp));
        when(marketInstallations.isManagedProduct(DOMAIN, "APPLICATION", "app-mkt")).thenReturn(true);
        assertEquals(403, assertThrows(ResponseStatusException.class, () -> service.update(editorCtx,
                new ObjectCoauthorService.UpdateInput(Kind.APPLICATION, "app-mkt", List.of("carol")), copy))
                .getStatusCode().value());
    }

    @Test
    void resolvesWriteFunctionActualKindAndRequiresWriteFunctionSave() {
        var fn = new Function();
        fn.setId("fn-w");
        fn.setDomainId(DOMAIN);
        fn.setOrigin(Function.ORIGIN_USER);
        fn.setOperation(Function.OPERATION_WRITE);
        fn.setPublished(true);
        fn.setCreatedBy("bob");
        when(functions.queryById("fn-w")).thenReturn(fn);
        when(authorization.decide(editorCtx, ObjectSave.request(Kind.WRITE_FUNCTION)))
                .thenReturn(Decision.denied("MANAGEMENT_FORBIDDEN", "No write function save"));

        assertEquals(403, assertThrows(ResponseStatusException.class, () -> service.update(editorCtx,
                new ObjectCoauthorService.UpdateInput(Kind.READ_FUNCTION, "fn-w", List.of("carol")), copy))
                .getStatusCode().value());
        verify(functions, never()).updateCoauthors(anyString(), anyString(), any());
    }

    @Test
    void metricAndProductUsePreMutationEffectiveOwnership() {
        var metric = new MetricView();
        metric.setId("m-1");
        metric.setDomainId(DOMAIN);
        metric.setOrigin(MetricView.ORIGIN_USER);
        metric.setStatus(MetricView.STATUS_PENDING_REVIEW);
        metric.setCreatedBy("alice");
        metric.setCoauthorIds(List.of());
        when(metrics.queryById("m-1", DOMAIN)).thenReturn(new Object[]{metric, "fn-1"});
        when(authorization.decide(editorCtx, ObjectSave.request(Kind.METRIC))).thenReturn(Decision.ALLOWED);
        when(authorization.decide(editorCtx, new ObjectAccess(
                new ObjectTarget(DOMAIN, Kind.METRIC, "m-1"), Verb.EDIT,
                new OwnerFacts("alice", DefinitionState.DRAFT, List.of()))))
                .thenReturn(Decision.denied("PRIVATE_DRAFT", "Only authors"));

        assertEquals(403, assertThrows(ResponseStatusException.class, () -> service.update(editorCtx,
                new ObjectCoauthorService.UpdateInput(Kind.METRIC, "m-1", List.of("bob")), copy))
                .getStatusCode().value());
        verify(metrics, never()).updateCoauthors(anyString(), anyString(), any());
    }
}
