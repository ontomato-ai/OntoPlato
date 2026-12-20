package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalog.ProductGraphCandidate;
import io.ontomato.dataengine.controller.ActionController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController.ProductGraphAuthorization;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController.ProductGraphGrant;
import io.ontomato.dataengine.controller.OntologyModelPanelReads;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import java.util.HashSet;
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
        var admin = mock(AdminService.class);
        var subject = new SubjectContext(new VerifiedIdentity("domain", "viewer", CredentialLimit.UNRESTRICTED),
                null, Map.of(), Set.of(), Set.of());
        var builtin = new BuiltinProductCatalog.Item(Kind.PANEL, "builtin-product-panel", "Builtin", true, List.of(), null);
        var catalog = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(builtin)));
        var graph = new GovernedProductGraph(store, catalog, apps, authorization, policies, model, actions, metrics, queryAccess, admin);
        var use = AuthorizationTypes.Verb.USE;
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PANEL, Set.of(use)))
                .thenReturn(Map.of(use, new ObjectVisibilityRange("viewer", Set.of(builtin.id()), false)));
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PROJECTION, Set.of(use)))
                .thenReturn(Map.of(use, new ObjectVisibilityRange("viewer", Set.of("projection"), false)));
        var candidates = List.of(new ProductGraphCandidate("app", true,
                JSONObject.of("id", "app", "framePanelId", builtin.id()), List.of()));
        when(apps.productGraphCandidates(subject, Set.of("panel", builtin.id()))).thenReturn(candidates);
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

        assertEquals(List.of("panel", builtin.id()), facts.panels().stream().map(GovernedProductGraph.Panel::id).toList());
        assertTrue(facts.panels().getLast().builtin());
        assertTrue(facts.projections().getFirst().shared());
        assertEquals(List.of(new GovernedProductGraph.DetailMapping("Example", "panel")), facts.objectDetailMappings());
        assertEquals(builtin.id(), facts.applications().getFirst().getString("framePanelId"));
        assertSame(grantFacts, facts.authorization());
        assertEquals(Map.of("Example", "Example name"), facts.objectTypes());
        assertTrue(facts.interfaces().isEmpty());
        assertEquals(Map.of("approve", "Approve"), facts.actions());
        assertTrue(facts.metrics().isEmpty());
        verifyNoInteractions(metrics);
    }

    @Test
    void graphSerializesAuthorizationWithTheStorageContractFieldNames() {
        var grant = new ProductGraphGrant("policy", AuthorizationTypes.Kind.ENTRY, "app/home",
                AuthorizationTypes.Verb.ENTER, "Enter");
        var policy = new AuthorizationTypes.PolicyRef("role", "policy", AuthorizationTypes.PolicyKind.OBJECT);
        var entry = new ApplicationCatalog.VisibleEntry("app/home", "app", Map.of("en", "Home"), "home");
        var authorization = new ProductGraphAuthorization(List.of(policy), "domain-policy",
                Map.of("policy", "Policy"), Map.of("role", "Role"), Map.of("PANEL", Set.of("shared")),
                "Domain", List.of(entry), List.of(grant));
        var facts = new GovernedProductGraph.Facts(List.of(), List.of(), List.of(), List.of(), authorization,
                Map.of(), Map.of(), Map.of(), Map.of());
        JsonNode json = new ObjectMapper().valueToTree(facts);
        assertEquals(Set.of("panels", "projections", "objectDetailMappings", "applications",
                "authorization", "objectTypes", "interfaces", "actions", "metrics"), fields(json));
        var auth = json.path("authorization");
        assertEquals(Set.of("rolePolicies", "domainPolicyId", "policyNames", "roleNames", "domainSharedByKind",
                "domainWideLabel", "entries", "policyGrants"), fields(auth));
        assertEquals(Set.of("id", "applicationId", "names", "pageKey"), fields(auth.at("/entries/0")));
        assertEquals(Set.of("roleId", "policyId", "kind"), fields(auth.at("/rolePolicies/0")));
        assertEquals(Set.of("policyId", "targetKind", "targetKey", "verb", "levelLabel"),
                fields(auth.at("/policyGrants/0")));
        assertEquals("ENTRY", auth.at("/policyGrants/0/targetKind").asText());
        assertEquals("ENTER", auth.at("/policyGrants/0/verb").asText());
        assertEquals("shared", auth.at("/domainSharedByKind/PANEL/0").asText());
    }

    private static Set<String> fields(JsonNode node) {
        var fields = new HashSet<String>();
        node.fieldNames().forEachRemaining(fields::add);
        return fields;
    }

    private static GovernedProductStore.GraphRow row(Kind kind, String id, String owner, Reference... references) {
        return new GovernedProductStore.GraphRow(new StoredRecord("domain", kind, id, owner, id, "ACTIVE", 1, "12",
                "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", null, List.of(references)), null);
    }
}
