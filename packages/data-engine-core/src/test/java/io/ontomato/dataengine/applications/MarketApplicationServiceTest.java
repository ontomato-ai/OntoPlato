package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.MarketInstallationController;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.BatchResult;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class MarketApplicationServiceTest {
    @Test
    void applicationPublicationAndInstallationRecordUseTheSameTransaction() {
        var txManager = mock(PlatformTransactionManager.class);
        var tx = new SimpleTransactionStatus();
        when(txManager.getTransaction(any())).thenReturn(tx);
        var catalog = mock(ApplicationCatalog.class);
        var products = mock(GovernedProductStorageService.class);
        var records = mock(MarketInstallationStore.class);
        var user = mock(User.class);
        var auth = mock(AuthorizationService.class);
        var subject = mock(AuthorizationService.SubjectContext.class);
        var identity = new AuthorizationService.VerifiedIdentity("target", "owner", AuthorizationService.CredentialLimit.UNRESTRICTED);
        when(user.getDomainId()).thenReturn("target");
        when(user.getId()).thenReturn("owner");
        when(auth.resolveSubject(any())).thenReturn(subject);
        when(subject.withJavaUserId("owner")).thenReturn(subject);
        when(subject.identity()).thenReturn(identity);
        when(catalog.require("app-test")).thenReturn(JSONObject.of("id", "app-test", "entry", JSONObject.of("renderer", "panels"), "panelUses", List.of()));
        when(products.batchUpsertForMarket(any(), eq(subject), isNull())).thenReturn(new BatchResult(List.of()));
        when(records.create(any())).thenThrow(new IllegalStateException("Storage refused"));

        var service = new MarketApplicationService(new TransactionTemplate(txManager), catalog, records, products,
                mock(GovernedEntryDependencies.class), auth, mock(AuthorizationPolicies.class),
                mock(JdbcAuthorizationStore.class), mock(SaTokenIdentityService.class));
        var artifact = new MarketApplicationService.PackageFacts(UUID.randomUUID(), "example:application:test",
                "Example package", "1.0.0", "^5.0.0", "sha256:" + "a".repeat(64), "public", "file", Map.of());
        var request = new MarketApplicationService.Publication(artifact, null, null, null, List.of(),
                AuthorizationPolicies.Selection.SELF);

        assertThrows(IllegalStateException.class, () -> service.publish("app-test", request, user));
        var writes = inOrder(txManager, products, catalog, records);
        writes.verify(txManager).getTransaction(any());
        writes.verify(products).batchUpsertForMarket(any(), eq(subject), isNull());
        writes.verify(catalog).publishMarketPanelSource(eq("app-test"), isNull(), eq(user), eq(true), isNull(), isNull(), any());
        writes.verify(records).create(argThat(record -> record.facts().title().equals("Example package")));
        writes.verify(txManager).rollback(tx);
        verify(txManager, never()).commit(any());
    }

    @Test
    void localMaintenanceRequiresMarketChangeBeforeCallingTheApplicationOwner() throws Exception {
        var service = mock(MarketApplicationService.class);
        var management = mock(ManagementRequestAccess.class);
        var user = mock(User.class);
        when(management.require(MarketInstallationController.CHANGE))
                .thenThrow(new ManagementRequestAccess.Denied(
                        new AuthorizationService.Decision(false, "MANAGEMENT_FORBIDDEN", "Permission denied")))
                .thenReturn(user);
        var http = MockMvcBuilders.standaloneSetup(new MarketApplicationController(service,
                        new WorkbenchServiceAuthentication("test-service"), management))
                .setControllerAdvice(new BaseControllerAdvice())
                .build();
        var path = "/internal/platform/applications/app-test/market/local-maintenance";

        http.perform(post(path).header(WorkbenchServiceAuthentication.HEADER, "test-service"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("MANAGEMENT_FORBIDDEN"));
        verifyNoInteractions(service);
        http.perform(post(path).header(WorkbenchServiceAuthentication.HEADER, "test-service"))
                .andExpect(status().isNoContent());
        verify(service).transfer("app-test", user);
    }

    @Test
    void adoptVerifiesOwnershipAndDefinitionsAndWritesRecordWithoutMutatingLiveApp() {
        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        var catalog = mock(ApplicationCatalog.class);
        var products = mock(GovernedProductStorageService.class);
        var records = mock(MarketInstallationStore.class);
        var user = mock(User.class);
        when(user.getDomainId()).thenReturn("target");
        when(user.getId()).thenReturn("owner");
        var app = JSONObject.of("id", "app-live", "domainId", "target");
        when(catalog.require("app-live")).thenReturn(app);
        when(records.findByProduct("target", "APPLICATION", "app-live")).thenReturn(List.of());
        var panelRecord = new io.ontomato.dataengine.productstorage.ProductStorageTypes.StoredRecord(
                "target", io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind.PANEL,
                "app-live-panel-1", "owner", "Main", "ACTIVE", 3, "v3", "t", "t", null, List.of());
        when(products.get(any())).thenReturn(new io.ontomato.dataengine.productstorage.ProductStorageTypes.GetResult(
                List.of(panelRecord), List.of()));
        when(records.isManagedProduct("target", "PANEL", "app-live-panel-1")).thenReturn(false);
        when(records.create(any())).thenAnswer(call -> call.getArgument(0));

        var service = new MarketApplicationService(new TransactionTemplate(txManager), catalog, records, products,
                mock(GovernedEntryDependencies.class), mock(AuthorizationService.class), mock(AuthorizationPolicies.class),
                mock(JdbcAuthorizationStore.class), mock(SaTokenIdentityService.class));
        var instanceId = UUID.randomUUID();
        var artifact = new MarketApplicationService.PackageFacts(instanceId, "example:application:live",
                "Live App", "1.0.0", "^5.0.0", "sha256:" + "a".repeat(64), "private", "file", Map.of());
        var adoption = new MarketApplicationService.Adoption(artifact, List.of(
                new MarketApplicationService.AdoptedDefinition(
                        io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind.PANEL,
                        "app-live-panel-1", "main")));

        var installed = service.adopt("app-live", adoption, user);
        org.junit.jupiter.api.Assertions.assertEquals(instanceId, installed.instanceId());
        org.junit.jupiter.api.Assertions.assertEquals(2, installed.facts().products().size());
        org.junit.jupiter.api.Assertions.assertEquals("app-live", installed.facts().products().get(0).id());
        org.junit.jupiter.api.Assertions.assertEquals("main", installed.facts().products().get(1).sourceId());
        org.junit.jupiter.api.Assertions.assertEquals("3", installed.facts().products().get(1).version());
        verify(catalog).requireDomainMaintainer(app, user);
        verify(catalog, never()).publishMarketPanelSource(any(), any(), any(), anyBoolean(), any(), any(), any());
    }
}
