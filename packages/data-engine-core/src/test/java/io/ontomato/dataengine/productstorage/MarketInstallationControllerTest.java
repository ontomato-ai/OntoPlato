package io.ontomato.dataengine.productstorage;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.ExecutionEngineAgentUsage;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentMatchers;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class MarketInstallationControllerTest {
    private static final String BASE = "/internal/product-storage/market-installations";
    private static final String SERVICE_TOKEN = "test-service";
    private static final UUID INSTANCE_ID = UUID.fromString("fcb251bd-6f5f-4ae6-89cd-774090d11de9");
    private static final String DEPLOYMENT_INSTALLATION = """
            {
              "instanceId": "fcb251bd-6f5f-4ae6-89cd-774090d11de9",
              "domainId": null,
              "facts": {
                "id": "example:identity-plugin:sign-in",
                "version": "1.2.3",
                "platformRange": "^5.0.0",
                "checksum": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "sourceLevel": "public",
                "acquisition": "file",
                "inputs": {"provider":{"id":"example", "scope":{"kind":"deployment"}}},
                "products": [{"kind":"provider","id":"example","version":"1.2.3","ownership":"installed"}],
                "grants": []
              }
            }
            """;

    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final MarketInstallationStore storage = mock(MarketInstallationStore.class);
    private final User user = mock(User.class);
    private final ManagementRequestAccess management = new ManagementRequestAccess(
            identity, authorization, new ManagementOperations(List.of(new MarketInstallationController.Operations())));
    private final MockMvc http = MockMvcBuilders.standaloneSetup(
            new MarketInstallationController(new WorkbenchServiceAuthentication(SERVICE_TOKEN), identity, management, storage))
            .setControllerAdvice(new BaseControllerAdvice())
            .build();

    @Test
    void deploymentAdminCanRegisterWithoutADomain() throws Exception {
        when(user.getId()).thenReturn(SystemUtils.SUPER_ADMIN);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(storage.createFromWorkbench(any())).thenAnswer(call -> call.getArgument(0));

        http.perform(post(BASE + "/create").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(DEPLOYMENT_INSTALLATION))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.domainId").value(org.hamcrest.Matchers.nullValue()))
                .andExpect(jsonPath("$.facts.inputs.provider.scope.kind").value("deployment"))
                .andExpect(jsonPath("$.facts.products[0].id").value("example"));
    }

    @Test
    void readGrantAllowsListingWithoutAllowingChanges() throws Exception {
        when(user.getId()).thenReturn("reader");
        when(user.getDomainId()).thenReturn("domain-a");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn("reader");
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.READ)))
                .thenReturn(new AuthorizationService.Decision(true, null, null));
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.CHANGE)))
                .thenReturn(new AuthorizationService.Decision(false, "MANAGEMENT_FORBIDDEN", "Permission denied"));

        http.perform(post(BASE + "/list").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.domainId").value("domain-a"));
        http.perform(post(BASE + "/create").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(DEPLOYMENT_INSTALLATION))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("MANAGEMENT_FORBIDDEN"));
        verify(storage).list("domain-a");
    }

    @Test
    void reportsChangeWithoutReadingInstallationRecordsWhenReadIsDenied() throws Exception {
        when(user.getId()).thenReturn("installer");
        when(user.getDomainId()).thenReturn("domain-a");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decideManagement(subject, List.of(MarketInstallationController.READ, MarketInstallationController.CHANGE)))
                .thenReturn(java.util.Map.of(
                        MarketInstallationController.READ, new AuthorizationService.Decision(false, "MANAGEMENT_FORBIDDEN", "Denied"),
                        MarketInstallationController.CHANGE, new AuthorizationService.Decision(true, null, null)));

        http.perform(post(BASE + "/access").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.canRead").value(false))
                .andExpect(jsonPath("$.canChange").value(true))
                .andExpect(jsonPath("$.installations").value(org.hamcrest.Matchers.nullValue()));
        verifyNoInteractions(storage);
    }

    @Test
    void domainChangeGrantCannotWriteADeploymentInstallation() throws Exception {
        when(user.getId()).thenReturn("administrator");
        when(user.getDomainId()).thenReturn("domain-a");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn("administrator");
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.CHANGE)))
                .thenReturn(new AuthorizationService.Decision(true, null, null));

        http.perform(post(BASE + "/create").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(DEPLOYMENT_INSTALLATION))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        verifyNoInteractions(storage);
    }

    @Test
    void genericWritesRejectExistingApplicationInstallationsAndSubmittedTransactionalProducts() throws Exception {
        allowMarketChanges();
        var db = mock(JdbcTemplate.class);
        var json = new ObjectMapper();
        var external = domainInstallation("provider");
        var app = domainInstallation("APPLICATION");
        var existing = json.readValue(app, Installation.class);
        when(db.query(anyString(), ArgumentMatchers.<RowMapper<Installation>>any(), eq(INSTANCE_ID), eq("domain-a")))
                .thenReturn(List.of(existing));
        var requests = httpWithRealStore(db, json);

        requests.perform(post(BASE + "/" + INSTANCE_ID + "/delete").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("MARKET_OWNER_TRANSACTION_REQUIRED"));
        requests.perform(post(BASE + "/update").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(external))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("MARKET_OWNER_TRANSACTION_REQUIRED"));
        requests.perform(post(BASE + "/create").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(domainInstallation("projection")))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("MARKET_OWNER_TRANSACTION_REQUIRED"));
        for (String kind : List.of("PLATFORM_COMPONENT_PACKAGE", "DOMAIN_COMPONENT_PACKAGE", "COMPONENT", "SKILL",
                "IDENTITY_PLUGIN", "DATA_ADAPTER", "DATA_ADAPTER_TYPE")) {
            requests.perform(post(BASE + "/create").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                            .contentType(MediaType.APPLICATION_JSON).content(domainInstallation(kind)))
                    .andExpect(status().isConflict())
                    .andExpect(jsonPath("$.code").value("MARKET_OWNER_TRANSACTION_REQUIRED"));
        }
        verify(db, never()).update(anyString(), any(Object[].class));
    }

    @Test
    void dependencyInventoryAllowsReadersToListDomainAndDeploymentDependencies() throws Exception {
        when(user.getId()).thenReturn("reader");
        when(user.getDomainId()).thenReturn("domain-a");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decideManagement(subject, List.of(MarketInstallationController.READ, MarketInstallationController.CHANGE)))
                .thenReturn(java.util.Map.of(
                        MarketInstallationController.READ, new AuthorizationService.Decision(true, null, null),
                        MarketInstallationController.CHANGE, new AuthorizationService.Decision(false, "MANAGEMENT_FORBIDDEN", "Denied")));
        var json = new ObjectMapper();
        var domainApp = json.readValue(domainInstallation("APPLICATION"), Installation.class);
        var deploymentPkg = json.readValue(DEPLOYMENT_INSTALLATION, Installation.class);
        when(storage.list("domain-a")).thenReturn(List.of(domainApp));
        when(storage.list(null)).thenReturn(List.of(deploymentPkg));

        http.perform(post(BASE + "/dependency-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2));
    }

    @Test
    void nodeOwnedInstallationsCanBeCreatedUpdatedAndDeleted() throws Exception {
        allowMarketChanges();
        var db = mock(JdbcTemplate.class);
        var json = new ObjectMapper();
        var external = domainInstallation("provider");
        var existing = json.readValue(external, Installation.class);
        when(db.query(anyString(), ArgumentMatchers.<RowMapper<Installation>>any(), eq(INSTANCE_ID), eq("domain-a")))
                .thenReturn(List.of(existing));
        when(db.update(anyString(), any(Object[].class))).thenReturn(1);
        var requests = httpWithRealStore(db, json);

        requests.perform(post(BASE + "/create").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(external))
                .andExpect(status().isCreated());
        requests.perform(post(BASE + "/update").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(domainInstallation("PANEL")))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("MARKET_OWNER_TRANSACTION_REQUIRED"));
        requests.perform(post(BASE + "/update").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content(external))
                .andExpect(status().isOk());
        requests.perform(post(BASE + "/" + INSTANCE_ID + "/delete").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN))
                .andExpect(status().isNoContent());
    }

    @Test
    void upgradeInventoryRestrictsDomainReaderToOwnDomain() throws Exception {
        allowDomainRead("domain-a");
        var json = new ObjectMapper();
        var domainA = json.readValue(domainInstallation("APPLICATION"), Installation.class);
        when(storage.list("domain-a")).thenReturn(List.of(domainA));

        http.perform(post(BASE + "/upgrade-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.domainId").value("domain-a"))
                .andExpect(jsonPath("$.installations.length()").value(1))
                .andExpect(jsonPath("$.installations[0].domainId").value("domain-a"))
                .andExpect(jsonPath("$.deploymentDependencies").doesNotExist());
        verify(storage).list("domain-a");
        verify(storage, never()).list(null);
        verify(storage, never()).listAll();
        verify(storage, never()).list("domain-b");
    }

    @Test
    void upgradeInventoryAllowsDomainlessSuperAdminToReadDeploymentAndAllDomains() throws Exception {
        when(user.getId()).thenReturn(SystemUtils.SUPER_ADMIN);
        when(user.getDomainId()).thenReturn(null);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        var json = new ObjectMapper();
        var deployment = json.readValue(DEPLOYMENT_INSTALLATION, Installation.class);
        var domainA = json.readValue(domainInstallation("APPLICATION"), Installation.class);
        var domainB = json.readValue(domainInstallation("APPLICATION").replace("\"domainId\": \"domain-a\"", "\"domainId\": \"domain-b\""), Installation.class);
        when(storage.listAll()).thenReturn(List.of(deployment, domainA, domainB));

        http.perform(post(BASE + "/upgrade-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.domainId").value(org.hamcrest.Matchers.nullValue()))
                .andExpect(jsonPath("$.installations.length()").value(3))
                .andExpect(jsonPath("$.installations[0].domainId").value(org.hamcrest.Matchers.nullValue()))
                .andExpect(jsonPath("$.installations[1].domainId").value("domain-a"))
                .andExpect(jsonPath("$.installations[2].domainId").value("domain-b"))
                .andExpect(jsonPath("$.deploymentDependencies").doesNotExist());
        verify(storage).listAll();
    }

    @Test
    void upgradeInventoryRejectsForgedDomainLists() throws Exception {
        allowDomainRead("domain-a");

        http.perform(post(BASE + "/upgrade-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON).content("{\"domainIds\":[\"domain-a\",\"domain-b\"]}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        http.perform(post(BASE + "/upgrade-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .param("domainIds", "domain-b"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        verifyNoInteractions(storage);
    }

    @Test
    void upgradeInventoryRejectsMissingReadGrantPreviewAndAgentExecution() throws Exception {
        when(user.getId()).thenReturn("member");
        when(user.getDomainId()).thenReturn("domain-a");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.READ)))
                .thenReturn(new AuthorizationService.Decision(false, "MANAGEMENT_FORBIDDEN", "Permission denied"));

        http.perform(post(BASE + "/upgrade-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("MANAGEMENT_FORBIDDEN"));
        http.perform(post(BASE + "/upgrade-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .header(PreviewExecution.HEADER, "preview"))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value("BUILD_TEST_UNSUPPORTED"));
        http.perform(post(BASE + "/upgrade-inventory").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .header(OntologyAgentAccess.AGENT_EXECUTION_HEADER, "1"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        verifyNoInteractions(storage);
    }

    @Test
    void executionEngineUsageReturnsCrossDomainAgentReferencesForDomainlessSuperAdmin() throws Exception {
        when(user.getId()).thenReturn(SystemUtils.SUPER_ADMIN);
        when(user.getDomainId()).thenReturn(null);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(storage.findAgentsUsingExecutionEngine("custom-engine")).thenReturn(List.of(
                new ExecutionEngineAgentUsage("domain-a", "Finance", "agent-1", "Finance Analyst"),
                new ExecutionEngineAgentUsage("domain-b", "domain-b", "agent-2", "Ops Helper")));

        http.perform(post(BASE + "/execution-engine-usage")
                        .header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"engineId\":\"custom-engine\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.engineId").value("custom-engine"))
                .andExpect(jsonPath("$.agents.length()").value(2))
                .andExpect(jsonPath("$.agents[0].domainId").value("domain-a"))
                .andExpect(jsonPath("$.agents[0].domainName").value("Finance"))
                .andExpect(jsonPath("$.agents[0].agentId").value("agent-1"))
                .andExpect(jsonPath("$.agents[0].agentName").value("Finance Analyst"))
                .andExpect(jsonPath("$.agents[1].domainName").value("domain-b"));
        verify(storage).findAgentsUsingExecutionEngine("custom-engine");
    }

    @Test
    void executionEngineUsageRejectsDomainScopedCallersPreviewAgentExecutionAndInvalidIds() throws Exception {
        allowDomainRead("domain-a");
        http.perform(post(BASE + "/execution-engine-usage")
                        .header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"engineId\":\"custom-engine\"}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        when(user.getId()).thenReturn(SystemUtils.SUPER_ADMIN);
        when(user.getDomainId()).thenReturn(null);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);

        http.perform(post(BASE + "/execution-engine-usage")
                        .header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .header(PreviewExecution.HEADER, "preview")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"engineId\":\"custom-engine\"}"))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value("BUILD_TEST_UNSUPPORTED"));
        http.perform(post(BASE + "/execution-engine-usage")
                        .header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                        .header(OntologyAgentAccess.AGENT_EXECUTION_HEADER, "1")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"engineId\":\"custom-engine\"}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));

        for (String badBody : List.of("{}", "{\"engineId\":\"\"}", "{\"engineId\":\"a..b\"}", "{\"engineId\":\"a_b\"}", "{\"engineId\":\"Upper\"}")) {
            http.perform(post(BASE + "/execution-engine-usage")
                            .header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN)
                            .contentType(MediaType.APPLICATION_JSON)
                            .content(badBody))
                    .andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        }
        verifyNoInteractions(storage);
    }

    private void allowDomainRead(String domainId) {
        when(user.getId()).thenReturn("reader");
        when(user.getDomainId()).thenReturn(domainId);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn("reader");
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.READ)))
                .thenReturn(new AuthorizationService.Decision(true, null, null));
    }

    private MockMvc httpWithRealStore(JdbcTemplate db, ObjectMapper json) {
        return MockMvcBuilders.standaloneSetup(new MarketInstallationController(new WorkbenchServiceAuthentication(SERVICE_TOKEN),
                        identity, management, new MarketInstallationStore(db, json)))
                .setControllerAdvice(new BaseControllerAdvice())
                .build();
    }

    private static String domainInstallation(String kind) {
        return DEPLOYMENT_INSTALLATION.replace("\"domainId\": null", "\"domainId\": \"domain-a\"")
                .replace("\"kind\":\"provider\"", "\"kind\":\"" + kind + "\"");
    }

    private void allowMarketChanges() {
        when(user.getId()).thenReturn("installer");
        when(user.getDomainId()).thenReturn("domain-a");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.CHANGE)))
                .thenReturn(new AuthorizationService.Decision(true, null, null));
    }
}
