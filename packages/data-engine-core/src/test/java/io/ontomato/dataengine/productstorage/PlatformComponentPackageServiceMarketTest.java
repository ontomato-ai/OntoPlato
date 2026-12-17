package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.PackageFacts;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.DeleteInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.MarketAdoptInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.MarketDeleteInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.MarketSaveInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageStore.PackageRecord;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class PlatformComponentPackageServiceMarketTest {
    private static final String DIGEST = "a".repeat(64);
    private final ObjectMapper json = new ObjectMapper();
    private final PlatformComponentPackageStore packages = mock(PlatformComponentPackageStore.class);
    private final GovernedProductStorageService storage = mock(GovernedProductStorageService.class);
    private final AuthorizationPolicies policies = mock(AuthorizationPolicies.class);
    private final ApplicationEntryPolicies entryPolicies = mock(ApplicationEntryPolicies.class);
    private final MarketInstallationStore installations = mock(MarketInstallationStore.class);
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final PlatformTransactionManager txManager = mock(PlatformTransactionManager.class);
    private final PlatformComponentPackageService service;

    PlatformComponentPackageServiceMarketTest() {
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        when(entryPolicies.lockAllDomains()).thenReturn(List.of("dom-a"));
        service = new PlatformComponentPackageService(
                packages, storage, policies, entryPolicies, installations, jdbc, new TransactionTemplate(txManager), json);
    }

    @Test
    void marketSaveDeleteAdoptAndOrdinarySyncRunInTransactions() throws Exception {
        var release = json.readTree("""
                {"name":"chora","version":"1.0.0","author":"Team","digest":"%s",
                 "entries":{"chora":"dist/index.mjs"},
                 "components":[{"componentId":"chora:Card","module":"chora","exportName":"Card","meaning":"Card"}]}
                """.formatted(DIGEST));
        var instanceId = UUID.randomUUID();
        var artifact = new PackageFacts(instanceId, "example:component-package:chora", "Chora", "1.0.0",
                "^5.0.0", "sha256:" + DIGEST, "public", "file", Map.of());
        when(installations.findByProduct(null, PlatformComponentPackageService.PRODUCT_KIND, "chora")).thenReturn(List.of());
        when(installations.findByMarketId(null, artifact.id())).thenReturn(List.of());
        when(installations.create(any())).thenAnswer(call -> call.getArgument(0));

        var saved = service.marketSave(new MarketSaveInput(null, release, artifact));
        assertEquals(instanceId, saved.installation().instanceId());
        assertEquals(null, saved.installation().domainId());
        assertEquals(PlatformComponentPackageService.PRODUCT_KIND, saved.installation().facts().products().getFirst().kind());
        assertEquals("chora", saved.installation().facts().products().getFirst().id());

        // Different market package cannot hijack the same platform slot
        when(installations.findByProduct(null, PlatformComponentPackageService.PRODUCT_KIND, "chora"))
                .thenReturn(List.of(saved.installation()));
        var foreign = new PackageFacts(UUID.randomUUID(), "other:component-package:chora", "Other", "1.0.0",
                "^5.0.0", "sha256:" + DIGEST, "public", "file", Map.of());
        assertEquals("MARKET_SLOT_CONFLICT", assertThrows(PlatformRefusalException.class,
                () -> service.marketSave(new MarketSaveInput(DIGEST, release, foreign))).code());

        // Market delete removes package and installation transactionally
        when(installations.get(null, instanceId)).thenReturn(saved.installation());
        when(packages.findPackage("chora")).thenReturn(new PackageRecord("chora", "1.0.0", DIGEST, release));
        when(packages.findMemberIdsByPackage("chora")).thenReturn(List.of("chora:Card"));
        service.marketDelete(new MarketDeleteInput(instanceId, "chora", DIGEST));
        verify(packages).deletePackage("chora");
        verify(installations).delete(null, instanceId);

        // Ordinary delete clears deployment market installation
        service.delete(new DeleteInput("chora", DIGEST));
        verify(installations).deleteByProduct(null, PlatformComponentPackageService.PRODUCT_KIND, "chora");

        // Adopt existing unmanaged platform package
        when(installations.findByProduct(null, PlatformComponentPackageService.PRODUCT_KIND, "chora")).thenReturn(List.of());
        var adopted = service.marketAdopt(new MarketAdoptInput("chora", DIGEST, artifact));
        assertEquals(instanceId, adopted.instanceId());
        assertEquals(2, adopted.facts().products().size());
    }

    @Test
    void deploymentMarketControllerRefusesDomainUsersAndAdmitsDomainlessSuperAdmin() throws Exception {
        var identity = mock(SaTokenIdentityService.class);
        var authorization = mock(AuthorizationService.class);
        var user = mock(User.class);
        var management = new ManagementRequestAccess(identity, authorization,
                new ManagementOperations(List.of(new MarketInstallationController.Operations())));
        var svc = mock(PlatformComponentPackageService.class);
        var http = MockMvcBuilders.standaloneSetup(new MarketPlatformComponentPackageController(
                        new WorkbenchServiceAuthentication("svc-token"), identity, management, svc))
                .setControllerAdvice(new BaseControllerAdvice())
                .build();

        // Domain admin rejected even with market.change
        when(user.getId()).thenReturn("domain-admin");
        when(user.getDomainId()).thenReturn("dom-a");
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.CHANGE)))
                .thenReturn(new AuthorizationService.Decision(true, null, null));

        http.perform(post("/internal/product-storage/platform-component-packages/market/delete")
                        .header(WorkbenchServiceAuthentication.HEADER, "svc-token")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"instanceId\":\"" + UUID.randomUUID() + "\",\"name\":\"chora\",\"expectedDigest\":\"" + DIGEST + "\"}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        verifyNoInteractions(svc);

        // Domainless superAdmin admitted
        when(user.getId()).thenReturn(SystemUtils.SUPER_ADMIN);
        when(user.getDomainId()).thenReturn(null);
        http.perform(post("/internal/product-storage/platform-component-packages/market/delete")
                        .header(WorkbenchServiceAuthentication.HEADER, "svc-token")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"instanceId\":\"" + UUID.randomUUID() + "\",\"name\":\"chora\",\"expectedDigest\":\"" + DIGEST + "\"}"))
                .andExpect(status().isNoContent());
    }
}
