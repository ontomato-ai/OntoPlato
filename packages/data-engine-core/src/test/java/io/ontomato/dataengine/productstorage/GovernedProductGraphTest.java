package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalog.ProductGraphCandidate;
import io.ontomato.dataengine.controller.ActionController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController.ProductGraphAuthorization;
import io.ontomato.dataengine.controller.OntologyModelPanelReads;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

class GovernedProductGraphTest {
    @Test
    void usesCatalogAndEdgesToProduceVisibleFactsWithoutCallerSuppliedCandidates() {
        var store = mock(GovernedProductStore.class);
        var apps = mock(ApplicationCatalog.class);
        var authorization = mock(AuthorizationService.class);
        var policies = mock(AuthorizationPolicyGovernanceController.class);
        var model = mock(OntologyModelPanelReads.class);
        var actions = mock(ActionController.class);
        var metrics = mock(OntologyQueryService.class);
        var queryAccess = mock(QueryAccessService.class);
        var subject = new SubjectContext(new VerifiedIdentity("domain", "viewer", CredentialLimit.UNRESTRICTED),
                null, Map.of(), Set.of(), Set.of());
        var fixed = new BuiltinProductCatalog.Item(Kind.PANEL, "builtin-product-panel", "Builtin", true, List.of());
        var catalog = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(1, List.of(fixed)));
        var graph = new GovernedProductGraph(store, catalog, apps, authorization, policies, model, actions, metrics, queryAccess);
        var use = AuthorizationTypes.Verb.USE;
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PANEL, Set.of(use)))
                .thenReturn(Map.of(use, new ObjectVisibilityRange(true, "viewer", Set.of(), false)));
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PROJECTION, Set.of(use)))
                .thenReturn(Map.of(use, new ObjectVisibilityRange(false, "viewer", Set.of("projection"), false)));
        var candidates = List.of(new ProductGraphCandidate("app", true,
                JSONObject.of("id", "app", "framePanelId", fixed.id()), List.of()));
        when(apps.productGraphCandidates(subject, Set.of("panel", fixed.id()))).thenReturn(candidates);
        var grantFacts = new ProductGraphAuthorization(List.of(), "domain-policy", Map.of(), Map.of(),
                Map.of("PROJECTION", Set.of("projection")), "Domain", List.of(), List.of());
        when(policies.productGraphAuthorization(subject, candidates)).thenReturn(grantFacts);
        when(store.graphRecords("domain")).thenReturn(List.of(
                row(Kind.PANEL, "panel", "viewer", new Reference(TargetKind.PROJECTION, "projection", "member.projection")),
                row(Kind.PANEL, "hidden-panel", "other"),
                row(Kind.PROJECTION, "projection", "other",
                        new Reference(TargetKind.ACTION, "approve", "projection.action"),
                        new Reference(TargetKind.METRIC, "metric", "projection.metric")),
                row(Kind.OBJECT_DETAIL, "Example", "other",
                        new Reference(TargetKind.OBJECT_TYPE, "Example", "object-detail.object-type"),
                        new Reference(TargetKind.PANEL, "panel", "object-detail.panel")),
                row(Kind.OBJECT_DETAIL, "HiddenExample", "other",
                        new Reference(TargetKind.PANEL, "hidden-panel", "object-detail.panel"))));
        when(model.productGraphLabels(subject, Set.of("Example"))).thenReturn(Map.of("Example", "Example name"));
        when(actions.productGraphLabel(subject, "approve")).thenReturn("Approve");
        var request = new MockHttpServletRequest();
        when(queryAccess.access(request)).thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN));

        var facts = graph.read(subject, request);

        assertEquals(List.of("panel", fixed.id()), facts.panels().stream().map(GovernedProductGraph.Panel::id).toList());
        assertTrue(facts.panels().getLast().builtin());
        assertTrue(facts.projections().getFirst().shared());
        assertEquals(List.of(new GovernedProductGraph.DetailMapping("Example", "panel")), facts.objectDetailMappings());
        assertEquals(fixed.id(), facts.applications().getFirst().getString("framePanelId"));
        assertSame(grantFacts, facts.authorization());
        assertEquals(Map.of("Example", "Example name"), facts.objectTypes());
        assertEquals(Map.of("approve", "Approve"), facts.actions());
        assertTrue(facts.metrics().isEmpty());
        verifyNoInteractions(metrics);
    }

    private static GovernedProductStore.GraphRow row(Kind kind, String id, String owner, Reference... references) {
        return new GovernedProductStore.GraphRow(new StoredRecord("domain", kind, id, owner, id, "ACTIVE", 1, "12",
                "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", null, List.of(references)), null);
    }
}
