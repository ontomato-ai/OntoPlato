package io.ontomato.dataengine.productstorage;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class MarketInstallationControllerTest {
    private static final String BASE = "/internal/product-storage/market-installations";
    private static final String SERVICE_TOKEN = "test-service";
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
        when(storage.create(any())).thenAnswer(call -> call.getArgument(0));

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
        http.perform(post(BASE + "/change-scope").header(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN))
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
}
