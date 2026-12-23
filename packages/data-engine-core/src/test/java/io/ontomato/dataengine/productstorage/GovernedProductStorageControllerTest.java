package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class GovernedProductStorageControllerTest {
    private static final String HEADER = WorkbenchServiceAuthentication.HEADER;
    private static final String SERVICE = "test-service";
    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final GovernedProductStorageService storage = mock(GovernedProductStorageService.class);
    private final GovernedProductGraph graph = mock(GovernedProductGraph.class);
    private final MockMvc http = MockMvcBuilders.standaloneSetup(
            new GovernedProductStorageController(new WorkbenchServiceAuthentication(SERVICE), identity,
                    authorization, storage, graph)).build();

    @Test
    void allRoutesRequireWorkbenchServiceAuthentication() throws Exception {
        for (String route : List.of("get", "revisions", "list", "upsert", "batch-upsert", "delete",
                "references/used-by", "policy-catalog", "product-graph")) {
            http.perform(body(route, "{}")).andExpect(status().isForbidden());
        }
        verifyNoInteractions(identity, storage, graph);
    }

    @Test
    void ownerAppMigrationUsesTheContractFieldNamesOverHttp() throws Exception {
        var item = new OwnerAppMigrationItem(Kind.PANEL, "panel", "app-requested");
        when(storage.migrateOwnerApps(new MigrateOwnerAppsInput("d", List.of(item))))
                .thenReturn(new MigrateOwnerAppsResult(List.of(new OwnerAppMigrationOutcome(
                        Kind.PANEL, "panel", "app-requested", OwnerAppMigrationStatus.CONFLICT, "app-existing"))));
        http.perform(body("migrate-owner-apps", """
                {"domainId":"d","items":[{"kind":"PANEL","id":"panel","appId":"app-requested"}]}
                """).header(HEADER, SERVICE))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.outcomes[0].id").value("panel"))
                .andExpect(jsonPath("$.outcomes[0].existingOwnerAppId").value("app-existing"))
                .andExpect(jsonPath("$.outcomes[0].resourceId").doesNotExist())
                .andExpect(jsonPath("$.outcomes[0].currentOwnerAppId").doesNotExist());
    }

    @Test
    void jacksonBindsNestedDefinitionAndReferencesForAuthorizedBatch() throws Exception {
        var user = mock(User.class);
        when(user.getId()).thenReturn("editor");
        when(user.getDomainId()).thenReturn("d");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn("editor");
        var subject = new SubjectContext(new VerifiedIdentity("d", "editor", CredentialLimit.UNRESTRICTED),
                null, Map.of(), Set.of(), Set.of());
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(storage.batchUpsert(any(), eq(subject))).thenAnswer(call -> {
            BatchInput input = call.getArgument(0);
            assertTrue(input.enforceUserAuthorization());
            assertEquals(17, input.items().getFirst().definition().at("/nested/0/value").asInt());
            assertEquals(List.of(new Reference(TargetKind.PROJECTION, "projection", "member.projection")),
                    input.items().getFirst().references());
            return new BatchResult(List.of());
        });
        http.perform(body("batch-upsert", """
                {"domainId":"d","enforceUserAuthorization":true,"items":[
                  {"kind":"PANEL","id":"panel","ownerId":"editor","name":"Panel","expectedRevision":0,
                   "definition":{"nested":[{"value":17}]},
                   "references":[{"targetKind":"PROJECTION","targetId":"projection","usage":"member.projection"}]}
                ]}
                """).header(HEADER, SERVICE).header("tk", "test-user"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.records").isArray());
        verify(storage).batchUpsert(any(), same(subject));
    }

    @Test
    void graphRequiresAnActiveUserInTheRequestedDomain() throws Exception {
        var request = body("product-graph", "{\"domainId\":\"d\"}").header(HEADER, SERVICE);
        http.perform(request).andExpect(status().isUnauthorized());
        var user = mock(User.class);
        when(user.getId()).thenReturn("editor");
        when(user.getDomainId()).thenReturn("another-domain");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        http.perform(request).andExpect(status().isForbidden());
        verifyNoInteractions(graph);
    }

    @Test
    void deleteReturnsTheStructuredConflictWithoutResolvingAUser() throws Exception {
        when(storage.delete(any(), isNull())).thenThrow(new GovernedProductStorageService.Conflict(HttpStatus.CONFLICT,
                "OBJECT_IN_USE", "In use", new UsedBy(
                        List.of(new ApplicationUse("app", Map.of("en", "App"), "entry-1", "/orders")),
                        List.of(new FrameUse("app", Map.of("en", "App"))),
                        List.of(), List.of(), List.of(), List.of(), List.of(), new HiddenCounts(1, 0, 0, 0))));
        http.perform(body("delete", """
                {"domainId":"d","kind":"PANEL","id":"panel","expectedRevision":1}
                """).header(HEADER, SERVICE)).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("OBJECT_IN_USE"))
                .andExpect(jsonPath("$.usedBy.applications[0].path").value("/orders"))
                .andExpect(jsonPath("$.usedBy.frames[0].id").value("app"))
                .andExpect(jsonPath("$.usedBy.hiddenCounts.panels").value(1));
        verifyNoInteractions(identity);
    }

    @Test
    void nullableOwnersUseTheSharedWireShape() throws Exception {
        var stored = new StoredRecord("d", Kind.AGENT, "seed", null, "Seed", "ACTIVE", 1, "10",
                "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", null, null);
        when(storage.get(any())).thenReturn(new GetResult(List.of(stored), List.of()));
        http.perform(body("get", """
                {"domainId":"d","kind":"AGENT","ids":["seed"]}
                """).header(HEADER, SERVICE)).andExpect(status().isOk())
                .andExpect(jsonPath("$.items[0].ownerId").hasJsonPath())
                .andExpect(jsonPath("$.items[0].ownerId").value(org.hamcrest.Matchers.nullValue()));
        verifyNoInteractions(identity);
    }

    @Test
    void policyCatalogValidatesDomainAndReturnsServiceScopedCatalog() throws Exception {
        http.perform(body("policy-catalog", "{\"domainId\":\"\"}").header(HEADER, SERVICE))
                .andExpect(status().isBadRequest());
        when(storage.policyCatalog(new PolicyCatalogInput("d", "zh-CN", true))).thenReturn(new PolicyCatalogResult(
                List.of(new PolicyCatalogItem("panel-1", "面板一", "说明", "owner-1")),
                List.of(),
                List.of(new PolicyCatalogItem("@ontomato/sdk:ObjectList", "ObjectList", null, null))));
        http.perform(body("policy-catalog", """
                {"domainId":"d","locale":"zh-CN","includeDistribution":true}
                """).header(HEADER, SERVICE))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.panels[0].id").value("panel-1"))
                .andExpect(jsonPath("$.panels[0].label").value("面板一"))
                .andExpect(jsonPath("$.panels[0].ownerId").value("owner-1"))
                .andExpect(jsonPath("$.components[0].id").value("@ontomato/sdk:ObjectList"))
                .andExpect(jsonPath("$.components[0].ownerId").doesNotExist());
        verifyNoInteractions(identity);
    }

    private static MockHttpServletRequestBuilder body(String route, String json) {
        return post("/internal/product-storage/" + route).contentType(MediaType.APPLICATION_JSON).content(json);
    }
}
