package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.List;
import java.util.Optional;
import java.util.Set;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.controller.sys.IdentityPluginAdminController;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.IdentityPluginSyncRunDao;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.DirectorySyncReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.SyncRunRecord;
import io.ontomato.dataengine.service.sys.impl.DomainIdentityContractTest;

class IdentityPluginAdminControllerTest {

    private static final String SECRET = "super-secret-value-must-never-leak-1234";
    private static final ObjectMapper JSON = new ObjectMapper();

    @Test
    void enforcesSuperAdminOnlyHidesSecretsAndMapsPluginErrors() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();

        IdentityPluginConfig plugin = new IdentityPluginConfig(
                "uino-dir", true, "http://uino:8090", SECRET, 10,
                Set.of(Capability.PASSWORD, Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("0 0 3 * * *", Set.of("A"), true, false));
        IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(plugin), "");
        IdentityPluginHttpClient stubHttp = new IdentityPluginHttpClient(new IdentityPluginSigner()) {
            @Override
            protected HttpResponse<String> send(HttpRequest request, Duration timeout, String pluginId, String path) {
                return IdentityPluginRegistryAndSignerTest.fakeResponse(200, """
                        {
                          "contractVersion":"v1","pluginVersion":"1.2.0","id":"uino-dir",
                          "displayName":{"zh-CN":"企业目录","en":"Enterprise Directory"},
                          "capabilities":["password","directory"]
                        }
                        """);
            }
        };
        IdentityPluginManifestCache cache = new IdentityPluginManifestCache(registry, stubHttp);
        DirectorySyncEngine syncEngine = mock(DirectorySyncEngine.class);
        IdentityPluginSyncRunDao runDao = mock(IdentityPluginSyncRunDao.class);
        SyncRunRecord sampleRun = new SyncRunRecord(
                "run-1", "uino-dir", "SYNC", "MANUAL", "superAdmin", "snap-1",
                "SUCCESS", 1000L, 2000L, "{}", null, null);
        when(runDao.findLatestByPlugin("uino-dir")).thenReturn(Optional.of(sampleRun));
        when(runDao.findRecentByPlugin("uino-dir", 20)).thenReturn(List.of(sampleRun));
        when(syncEngine.preview(eq("uino-dir"), eq("MANUAL"), any()))
                .thenReturn(new DirectorySyncReport("run-2", "uino-dir", "PREVIEW", "SUCCESS", "snap-2",
                        "2026-12-01T10:00:00Z", "2026-12-01T10:00:01Z", List.of(), 0, List.of(), List.of(), null, null));
        when(syncEngine.sync(eq("uino-dir"), eq("MANUAL"), any()))
                .thenThrow(new IdentityPluginException(409, "SYNC_ALREADY_RUNNING", "already running", true));

        IdentityPluginAdminController controller = new IdentityPluginAdminController(registry, cache, syncEngine, runDao);

        // 1. Ordinary user & domain admin are refused on all endpoints.
        f.login("alice", "A");
        assertThrows(ServiceException.class, controller::listPlugins);
        assertThrows(ServiceException.class, () -> controller.previewDirectory("uino-dir"));
        f.login("admin-a", "A");
        assertThrows(ServiceException.class, () -> controller.syncDirectory("uino-dir"));
        assertThrows(ServiceException.class, () -> controller.listDirectoryRuns("uino-dir", 20));

        // 2. superAdmin can list plugins, refresh, preview, view runs; ZERO secret in serialized JSON.
        f.login("superAdmin", null);
        var listResp = controller.listPlugins();
        assertEquals(200, listResp.getStatusCode().value());
        String serialized = JSON.writeValueAsString(listResp.getBody());
        assertFalse(serialized.contains(SECRET), "sharedSecret must never appear in admin response");
        assertFalse(serialized.contains("http://uino:8090"), "internal baseUrl need not leak in admin response");
        var view = listResp.getBody().getData().getFirst();
        assertEquals("uino-dir", view.id());
        assertEquals("READY", view.status());
        assertEquals("1.2.0", view.pluginVersion());
        assertEquals("run-1", view.latestRun().runId());

        var previewResp = controller.previewDirectory("uino-dir");
        assertEquals(200, previewResp.getStatusCode().value());

        var conflictResp = controller.syncDirectory("uino-dir");
        assertEquals(409, conflictResp.getStatusCode().value());

        var notFoundResp = controller.listDirectoryRuns("missing-plugin", 20);
        assertEquals(404, notFoundResp.getStatusCode().value());
    }
}
