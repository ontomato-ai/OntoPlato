package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.MarketInstallationController;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.BatchResult;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.GetResult;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Kind;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Reference;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.StoredRecord;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.TargetKind;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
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
                        new WorkbenchServiceAuthentication("test-service"), management, mock(SaTokenIdentityService.class)))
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
    void adoptVerifiesReachabilityRevisionAndEntriesAndRefusesUnrelatedOrStaleDefinitions() {
        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        var catalog = mock(ApplicationCatalog.class);
        var products = mock(GovernedProductStorageService.class);
        var records = mock(MarketInstallationStore.class);
        var user = mock(User.class);
        when(user.getDomainId()).thenReturn("target");
        when(user.getId()).thenReturn("owner");
        var use = new ApplicationPanelUse("main", "app-live:main", "app-live-panel-1", "/live/main", null, Map.of("en", "Main"));
        var app = JSONObject.of("id", "app-live", "domainId", "target", "panelUses", List.of(use));
        when(catalog.require("app-live")).thenReturn(app);
        when(records.findByProduct("target", "APPLICATION", "app-live")).thenReturn(List.of());
        var panelRecord = new StoredRecord(
                "target", Kind.PANEL, "app-live-panel-1", "owner", "Main", "ACTIVE", 3, "v3", "t", "t", null,
                List.of(new Reference(TargetKind.PROJECTION, "app-live-proj-1", "member")));
        var projRecord = new StoredRecord(
                "target", Kind.PROJECTION, "app-live-proj-1", "owner", "Intro", "ACTIVE", 2, "v2", "t", "t", null, List.of());
        when(products.get(argThat(input -> input != null && input.kind() == Kind.PANEL && input.ids().contains("app-live-panel-1"))))
                .thenReturn(new GetResult(List.of(panelRecord), List.of()));
        when(products.get(argThat(input -> input != null && input.kind() == Kind.PROJECTION && input.ids().contains("app-live-proj-1"))))
                .thenReturn(new GetResult(List.of(projRecord), List.of()));
        when(records.isManagedProduct(eq("target"), anyString(), anyString())).thenReturn(false);
        when(records.create(any())).thenAnswer(call -> call.getArgument(0));

        var service = new MarketApplicationService(new TransactionTemplate(txManager), catalog, records, products,
                mock(GovernedEntryDependencies.class), mock(AuthorizationService.class), mock(AuthorizationPolicies.class),
                mock(JdbcAuthorizationStore.class), mock(SaTokenIdentityService.class));
        var instanceId = UUID.randomUUID();
        var artifact = new MarketApplicationService.PackageFacts(instanceId, "example:application:live",
                "Live App", "1.0.0", "^5.0.0", "sha256:" + "a".repeat(64), "private", "file", Map.of());

        // Rejects an unrelated domain panel not wired into the application.
        var unrelated = new MarketApplicationService.Adoption(artifact, List.of(
                new MarketApplicationService.AdoptedDefinition(Kind.PANEL, "standalone-other-panel", "main", 1)),
                List.of("main"));
        var unrelatedError = assertThrows(PlatformRefusalException.class, () -> service.adopt("app-live", unrelated, user));
        assertEquals("MARKET_ADOPT_MISMATCH", unrelatedError.code());

        // Rejects a stale expectedRevision.
        var staleRevision = new MarketApplicationService.Adoption(artifact, List.of(
                new MarketApplicationService.AdoptedDefinition(Kind.PANEL, "app-live-panel-1", "main", 2)),
                List.of("main"));
        var staleError = assertThrows(PlatformRefusalException.class, () -> service.adopt("app-live", staleRevision, user));
        assertEquals("REVISION_CONFLICT", staleError.code());

        // Rejects changed entry list.
        var staleEntries = new MarketApplicationService.Adoption(artifact, List.of(
                new MarketApplicationService.AdoptedDefinition(Kind.PANEL, "app-live-panel-1", "main", 3)),
                List.of("other-entry"));
        var entryError = assertThrows(PlatformRefusalException.class, () -> service.adopt("app-live", staleEntries, user));
        assertEquals("REVISION_CONFLICT", entryError.code());

        // Accepts reachable panel + projection with exact revisions and entry IDs.
        var adoption = new MarketApplicationService.Adoption(artifact, List.of(
                new MarketApplicationService.AdoptedDefinition(Kind.PANEL, "app-live-panel-1", "main", 3),
                new MarketApplicationService.AdoptedDefinition(Kind.PROJECTION, "app-live-proj-1", "intro", 2)),
                List.of("main"));
        var installed = service.adopt("app-live", adoption, user);
        assertEquals(instanceId, installed.instanceId());
        assertEquals(3, installed.facts().products().size());
        assertEquals("app-live", installed.facts().products().get(0).id());
        assertEquals("main", installed.facts().products().get(1).sourceId());
        assertEquals("3", installed.facts().products().get(1).version());
        assertEquals("intro", installed.facts().products().get(2).sourceId());
        assertEquals("2", installed.facts().products().get(2).version());
        verify(catalog, times(4)).requireDomainMaintainer(app, user);
        verify(catalog, never()).publishMarketPanelSource(any(), any(), any(), anyBoolean(), any(), any(), any());
    }

    @Test
    void exportDependenciesAuthorizesByApplicationMaintenanceAndReturnsOnlyMatchedRedactedFacts() throws Exception {
        var catalog = mock(ApplicationCatalog.class);
        var records = mock(MarketInstallationStore.class);
        var user = mock(User.class);
        when(user.getDomainId()).thenReturn("target");
        when(user.getId()).thenReturn("maintainer-without-market-read");
        var app = JSONObject.of("id", "app-export", "domainId", "target");
        when(catalog.find("app-export")).thenReturn(Optional.of(app));
        when(catalog.find("app-draft")).thenReturn(Optional.empty());

        var platformCompId = UUID.randomUUID();
        var domainSkillId = UUID.randomUUID();
        var unrelatedId = UUID.randomUUID();
        var platformComp = new MarketInstallationStore.Installation(platformCompId, null,
                new MarketInstallationStore.Facts(
                        "example:component-package:charts", "Charts", "1.2.0", "^5.0.0", "sha256:" + "a".repeat(64),
                        "public", "source",
                        Map.of(),
                        List.of(
                                new MarketInstallationStore.Product("PLATFORM_COMPONENT_PACKAGE", "@example/charts", "1.2.0", "installed", "@example/charts"),
                                new MarketInstallationStore.Product("COMPONENT", "@example/charts:Chart", "1.2.0", "installed", "@example/charts:Chart"),
                                new MarketInstallationStore.Product("COMPONENT", "@example/charts:Unused", "1.2.0", "installed", "@example/charts:Unused")),
                        List.of(new MarketInstallationStore.Grant("p1", "COMPONENT", "@example/charts:Chart", "USE"))));
        var domainSkill = new MarketInstallationStore.Installation(domainSkillId, "target",
                new MarketInstallationStore.Facts(
                        "example:skill:audit", "Audit", "1.0.0", "^5.0.0", "sha256:" + "b".repeat(64),
                        "public", "file",
                        Map.of(),
                        List.of(new MarketInstallationStore.Product("SKILL", "audit", "1", "installed", "audit")),
                        List.of()));
        var unrelatedApp = new MarketInstallationStore.Installation(unrelatedId, "target",
                new MarketInstallationStore.Facts(
                        "example:application:secret", "Secret", "1.0.0", "^5.0.0", "sha256:" + "c".repeat(64),
                        "private", "file",
                        Map.of(),
                        List.of(new MarketInstallationStore.Product("PANEL", "secret-panel", "1", "installed", "secret")),
                        List.of()));
        when(records.list("target")).thenReturn(List.of(domainSkill, unrelatedApp));
        when(records.list(null)).thenReturn(List.of(platformComp));

        var service = new MarketApplicationService(new TransactionTemplate(mock(PlatformTransactionManager.class)),
                catalog, records, mock(GovernedProductStorageService.class), mock(GovernedEntryDependencies.class),
                mock(AuthorizationService.class), mock(AuthorizationPolicies.class),
                mock(JdbcAuthorizationStore.class), mock(SaTokenIdentityService.class));
        var management = mock(ManagementRequestAccess.class);
        var identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenReturn(user);
        var http = MockMvcBuilders.standaloneSetup(new MarketApplicationController(
                        service, new WorkbenchServiceAuthentication("test-service"), management, identity))
                .setControllerAdvice(new BaseControllerAdvice())
                .build();

        http.perform(post("/internal/platform/applications/app-export/market/export-dependencies")
                        .header(WorkbenchServiceAuthentication.HEADER, "test-service")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"references":[
                                  {"kind":"COMPONENT_PACKAGE","id":"@example/charts"},
                                  {"kind":"COMPONENT","id":"@example/charts:Chart"}
                                ]}
                                """))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(1))
                .andExpect(jsonPath("$[0].instanceId").value(platformCompId.toString()))
                .andExpect(jsonPath("$[0].facts.id").value("example:component-package:charts"))
                .andExpect(jsonPath("$[0].facts.products.length()").value(2))
                .andExpect(jsonPath("$[0].facts.grants.length()").value(0));

        // Never checks market.read or market.change; only checks application maintenance.
        verifyNoInteractions(management);
        verify(catalog).requireDomainMaintainer(app, user);

        // Unpublished builder draft export authorizes via app-builder access instead of published catalogue entry.
        http.perform(post("/internal/platform/applications/app-draft/market/export-dependencies")
                        .header(WorkbenchServiceAuthentication.HEADER, "test-service")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"draft":true,"references":[
                                  {"kind":"SKILL","id":"audit"}
                                ]}
                                """))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(1))
                .andExpect(jsonPath("$[0].instanceId").value(domainSkillId.toString()))
                .andExpect(jsonPath("$[0].facts.products.length()").value(1));
        verify(catalog).requireAppBuilderAccess(user);
    }
}
