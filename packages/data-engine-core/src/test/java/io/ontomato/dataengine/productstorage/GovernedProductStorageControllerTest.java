package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.util.ReflectionTestUtils;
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
    void revisionsReturnAuthoritativeScopesOnlyForTheVerifiedPersonalOwner() throws Exception {
        var jdbc = new JdbcTemplate(new DriverManagerDataSource(
                "jdbc:h2:mem:" + UUID.randomUUID() + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", ""));
        jdbc.execute("""
                CREATE TABLE governed_product_object (
                    domain_id text, kind text, id text, scope text, owner_id text, owner_app_id text, coauthor_ids text,
                    name text, status text, revision int DEFAULT 1, xmin int DEFAULT 1,
                    created_at timestamp with time zone DEFAULT now(), updated_at timestamp with time zone DEFAULT now()
                )
                """);
        jdbc.execute("""
                CREATE TABLE sys_application (
                    domain_id text, id text, owner_user_id text, coauthor_ids text, xmin int
                )
                """);
        jdbc.update("""
                INSERT INTO governed_product_object(domain_id, kind, id, scope, owner_id) VALUES
                    ('d', 'PANEL', 'domain-panel', 'domain', 'other'),
                    ('d', 'PANEL', 'my-panel', 'personal', 'owner'),
                    ('d', 'PANEL', 'other-panel', 'personal', 'other'),
                    ('elsewhere', 'PANEL', 'other-panel', 'personal', 'owner'),
                    ('d', 'PROJECTION', 'other-panel', 'personal', 'owner')
                """);
        var store = new GovernedProductStore(jdbc, new ObjectMapper());
        var service = new GovernedProductStorageService(store, null, null, null, null, null, null, null, null);
        var permissions = mock(UserPermissionSvc.class);
        var identity = spy(new SaTokenIdentityService(permissions, mock(DomainMembershipSvc.class)));
        doReturn(new QueryAccessService.GrantUser("owner", "d")).when(identity).getCurrentUser();
        doReturn(null).when(identity).getCurrentUserDataPermission();
        doReturn(null).when(identity).getCurrentCredentialExpiresAt();
        when(permissions.hasResolvedDomainMember("owner", "d")).thenReturn(true);
        var controller = new GovernedProductStorageController(new WorkbenchServiceAuthentication(SERVICE), identity,
                authorization, service, graph);
        ReflectionTestUtils.setField(controller, "queryAccess", new QueryAccessService(identity, permissions, null));
        var mvc = MockMvcBuilders.standaloneSetup(controller).build();
        String targets = """
                "targets":[{"kind":"PANEL","id":"domain-panel"},
                           {"kind":"PANEL","id":"my-panel"},{"kind":"PANEL","id":"other-panel"}]}
                """;
        String request = "{\"domainId\":\"d\",";
        try (var sessions = mockStatic(SaTokenSession.class)) {
            for (String option : List.of("", "\"includePersonal\":false,")) {
                mvc.perform(body("revisions", request + option + targets).header(HEADER, SERVICE))
                        .andExpect(status().isOk())
                        .andExpect(jsonPath("$.items[*].id", org.hamcrest.Matchers.contains("domain-panel")))
                        .andExpect(jsonPath("$.items[0].scope").value("domain"));
            }
            verify(identity, never()).getCurrentUser();
            String personal = request + "\"includePersonal\":true," + targets;
            mvc.perform(body("revisions", personal).header(HEADER, SERVICE)).andExpect(status().isForbidden());
            sessions.when(SaTokenSession::isInteractiveLogin).thenReturn(true);
            sessions.when(() -> SaTokenSession.currentInteractiveTokenFor("owner", "d")).thenReturn("login");
            mvc.perform(body("revisions", personal.replace("\"d\"", "\"elsewhere\"")).header(HEADER, SERVICE))
                    .andExpect(status().isForbidden());
            mvc.perform(body("revisions", personal).header(HEADER, SERVICE)).andExpect(status().isOk())
                    .andExpect(jsonPath("$.items[*].id", org.hamcrest.Matchers.contains("domain-panel", "my-panel")))
                    .andExpect(jsonPath("$.items[*].scope", org.hamcrest.Matchers.contains("domain", "personal")));
        }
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
