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
import io.ontomato.dataengine.productstorage.ProductStorageTypes.DeleteInput;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Target;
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
import java.util.Set;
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
        writes.verify(catalog).lockEntryEventStream();
        writes.verify(products).batchUpsertForMarket(any(), eq(subject), isNull());
        writes.verify(catalog).publishMarketPanelSource(eq("app-test"), isNull(), eq(user), eq(true), isNull(), isNull(), any());
        writes.verify(records).create(argThat(record -> record.facts().title().equals("Example package")));
        writes.verify(txManager).rollback(tx);
        verify(txManager, never()).commit(any());
    }

    @Test
    void appCreatorUninstallsAnUpgradePanelAuthorizedThroughItsApplication() {
        var catalog = mock(ApplicationCatalog.class);
        var installations = mock(MarketInstallationStore.class);
        var products = mock(GovernedProductStorageService.class);
        var authorization = mock(AuthorizationService.class);
        var identity = mock(SaTokenIdentityService.class);
        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenReturn(new SimpleTransactionStatus());
        var user = mock(User.class);
        var domain = "target";
        var appId = "app-test";
        var creator = "creator";
        var panel = new Target(Kind.PANEL, "maintainer-added-panel");
        var installationId = UUID.randomUUID();
        var installation = new MarketInstallationStore.Installation(installationId, domain,
                new MarketInstallationStore.Facts("example:application:test", "Example", "1.1.0", "^5.0.0",
                        "sha256:" + "a".repeat(64), "public", "file", Map.of(), List.of(
                        new MarketInstallationStore.Product("APPLICATION", appId, "1.1.0", "installed", null),
                        new MarketInstallationStore.Product("PANEL", panel.id(), "1", "installed", null)), List.of()));
        when(user.getDomainId()).thenReturn(domain);
        when(user.getId()).thenReturn(creator);
        when(identity.workbenchSubjectId(user)).thenReturn(creator);
        var actor = new AuthorizationService.VerifiedIdentity(domain, creator, AuthorizationService.CredentialLimit.UNRESTRICTED);
        var subject = new AuthorizationService.SubjectContext(actor, null, Map.of(), Set.of(), Set.of());
        when(authorization.resolveSubject(actor)).thenReturn(subject);
        when(installations.findByProduct(domain, "APPLICATION", appId)).thenReturn(List.of(installation));
        var service = new MarketApplicationService(new TransactionTemplate(txManager), catalog, installations, products,
                mock(GovernedEntryDependencies.class), authorization, mock(AuthorizationPolicies.class),
                mock(JdbcAuthorizationStore.class), identity);

        service.uninstall(appId, user);

        var writes = inOrder(products, catalog, installations);
        writes.verify(catalog).lockEntryEventStream();
        writes.verify(products).requireDeleteAuthorized(domain, panel, subject, installationId);
        writes.verify(catalog).deleteDomainApplication(appId, user, installationId);
        writes.verify(products).deletePreauthorized(new DeleteInput(domain, Kind.PANEL, panel.id(), null, false,
                null, null, List.of(panel), false), subject, installationId);
        writes.verify(installations).delete(domain, installationId);
    }

    @Test
    void verifiedInstallationCanUpgradeAndUninstallWhileLocalDeletionIsDenied() {
        String domain = "target";
        String appId = "app-market";
        String owner = "owner";
        var id = UUID.randomUUID();
        var db = mock(org.springframework.jdbc.core.JdbcTemplate.class);
        var txManager = mock(PlatformTransactionManager.class);
        when(txManager.getTransaction(any())).thenAnswer(call -> new SimpleTransactionStatus());
        var transactions = new TransactionTemplate(txManager);
        var installations = mock(MarketInstallationStore.class);
        var facts = new MarketInstallationStore.Facts("example:application:market", "Market app", "1.0.0",
                "^5.0.0", "sha256:" + "a".repeat(64), "public", "file", Map.of(),
                List.of(new MarketInstallationStore.Product("APPLICATION", appId, "1.0.0", "installed", null)), List.of());
        var previous = new MarketInstallationStore.Installation(id, domain, facts);
        when(installations.findByProduct(domain, "APPLICATION", appId)).thenReturn(List.of(previous));
        when(installations.blocksProductWrite(eq(domain), eq("APPLICATION"), eq(appId), nullable(UUID.class))).thenCallRealMethod();
        when(installations.update(any())).thenAnswer(call -> call.getArgument(0));

        // Keep the application row and its write boundary real while substituting the JDBC and installation records.
        var dataSource = new org.springframework.jdbc.datasource.DriverManagerDataSource(
                "jdbc:h2:mem:" + UUID.randomUUID() + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", "");
        var registryDb = new org.springframework.jdbc.core.JdbcTemplate(dataSource);
        registryDb.execute("CREATE TABLE sys_application (id text, domain_id text, kind text)");
        registryDb.update("INSERT INTO sys_application VALUES (?, ?, 'product')", appId, domain);
        var store = new JdbcAuthorizationStore(registryDb, null);
        org.springframework.test.util.ReflectionTestUtils.setField(store, "installations", installations);
        var subjects = mock(io.ontomato.dataengine.service.authorization.AuthorizationSubjects.class);
        when(subjects.resolveRoles(domain, owner)).thenReturn(
                new io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution(
                        Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true));
        var auth = new AuthorizationService(subjects, store, new io.ontomato.dataengine.service.authorization.ManagementOperations(
                List.of(new io.ontomato.dataengine.service.authorization.ObjectSave())), null, null);
        var identity = mock(SaTokenIdentityService.class);
        var user = mock(User.class);
        when(user.getDomainId()).thenReturn(domain);
        when(user.getId()).thenReturn(owner);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn(owner);
        var access = mock(ApplicationAccess.class);
        var app = JSONObject.of("id", appId, "domainId", domain, "ownerUserId", owner, "kind", "product",
                "names", JSONObject.of("en", "Market app"), "panelSettings", new JSONObject(),
                "entry", JSONObject.of("renderer", "panels", "path", "/applications/" + appId),
                "groups", List.of(), "panelUses", List.of());
        var catalog = spy(new ApplicationCatalog(db, transactions, access, "{}", mock(ApplicationIconCatalog.class),
                identity, mock(io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory.class),
                auth, EntryAuthorizationFixture.allPanelsPresent()));
        doReturn(List.of(app)).when(catalog).all();
        org.springframework.test.util.ReflectionTestUtils.setField(store, "applications", catalog);
        var products = mock(GovernedProductStorageService.class);
        when(products.batchUpsertForMarket(any(), any(), eq(id))).thenReturn(new BatchResult(List.of()));
        var service = new MarketApplicationService(transactions, catalog, installations, products,
                mock(GovernedEntryDependencies.class), auth, mock(AuthorizationPolicies.class), store, identity);
        var registration = new ApplicationController.PanelRegistration(
                new ApplicationController.PanelEntry("/applications/" + appId, "panels"), List.of(), null, null);

        org.springframework.web.context.request.RequestContextHolder.setRequestAttributes(
                new org.springframework.web.context.request.ServletRequestAttributes(new org.springframework.mock.web.MockHttpServletRequest()));
        try {
            assertEquals(403, assertThrows(org.springframework.web.server.ResponseStatusException.class,
                    () -> catalog.deleteDomainApplication(appId, user)).getStatusCode().value());
            assertEquals(403, assertThrows(org.springframework.web.server.ResponseStatusException.class,
                    () -> catalog.prepareMarketPanelSource(appId, registration, user, false, UUID.randomUUID()))
                    .getStatusCode().value());
            var prepared = service.prepare(appId, new MarketApplicationService.Prepared("1.0.0", registration), user);
            var artifact = new MarketApplicationService.PackageFacts(id, facts.id(), facts.title(), "1.1.0",
                    facts.platformRange(), facts.checksum(), facts.sourceLevel(), facts.acquisition(), Map.of());
            var installed = service.publish(appId, new MarketApplicationService.Publication(artifact, "1.0.0",
                    registration, (ApplicationPanelReferences.References) prepared.get("references"), List.of(),
                    AuthorizationPolicies.Selection.SELF), user);
            assertEquals("1.1.0", installed.facts().version());

            service.uninstall(appId, user);

            verify(access, atLeastOnce()).requireProductWrite(app, id);
            verify(db).update("DELETE FROM sys_application WHERE id=? AND domain_id=?", appId, domain);
            verify(installations).delete(domain, id);
        } finally {
            org.springframework.web.context.request.RequestContextHolder.resetRequestAttributes();
        }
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
