package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Path;

import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.controller.sys.IdentityPluginAdminController;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.IdentityPluginSyncRunDao;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.DirectorySyncReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.SyncRunRecord;
import io.ontomato.dataengine.service.sys.impl.DomainIdentityContractTest;

class IdentityPluginAdminControllerTest {

    private static final String SECRET = "super-secret-value-must-never-leak-1234";
    private static final ObjectMapper JSON = new ObjectMapper();

    @TempDir Path root;

    @Test
    void enforcesSuperAdminOnlyHidesSecretsAndMapsPluginErrors() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();

        IdentityPluginConfig plugin = new IdentityPluginConfig("example-directory", true, 10,
                Set.of(Capability.PASSWORD, Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("0 0 3 * * *", Set.of("A"), true, false),
                Map.of("bindPassword", SECRET, "url", "ldaps://directory.example.com"));
        IdentityPluginTestJar.install(root, plugin.id(), 1, IdentityPluginTestJar.Provider.class);
        try (IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(plugin), root, "")) {
            checkAdminEndpoints(f, registry);
        }
    }

    private void checkAdminEndpoints(DomainIdentityContractTest.Fixture f, IdentityPluginRegistry registry)
            throws Exception {
        DirectorySyncEngine syncEngine = mock(DirectorySyncEngine.class);
        IdentityPluginSyncRunDao runDao = mock(IdentityPluginSyncRunDao.class);
        SyncRunRecord sampleRun = new SyncRunRecord(
                "run-1", "example-directory", "SYNC", "MANUAL", "superAdmin", "snap-1",
                "SUCCESS", 1000L, 2000L, "{}", null, null);
        when(runDao.findLatestByPlugin("example-directory")).thenReturn(Optional.of(sampleRun));
        when(runDao.findRecentByPlugin("example-directory", 20)).thenReturn(List.of(sampleRun));
        when(syncEngine.preview(eq("example-directory"), eq("MANUAL"), any()))
                .thenReturn(new DirectorySyncReport("run-2", "example-directory", "PREVIEW", "SUCCESS", "snap-2",
                        "2026-12-01T10:00:00Z", "2026-12-01T10:00:01Z", List.of(), 0, List.of(), List.of(), null, null));
        when(syncEngine.sync(eq("example-directory"), eq("MANUAL"), any()))
                .thenThrow(new IdentityPluginException(409, "SYNC_ALREADY_RUNNING", "already running"));

        IdentityPluginAdminController controller = new IdentityPluginAdminController(registry, syncEngine, runDao);

        // 1. Ordinary user & domain admin are refused on all endpoints.
        f.login("alice", "A");
        assertThrows(ServiceException.class, controller::listPlugins);
        assertThrows(ServiceException.class, () -> controller.previewDirectory("example-directory"));
        f.login("admin-a", "A");
        assertThrows(ServiceException.class, () -> controller.syncDirectory("example-directory"));
        assertThrows(ServiceException.class, () -> controller.listDirectoryRuns("example-directory", 20));

        // 2. superAdmin can list plugins, preview, view runs; ZERO secret in serialized JSON.
        f.login("superAdmin", null);
        var listResp = controller.listPlugins();
        assertEquals(200, listResp.getStatusCode().value());
        String serialized = JSON.writeValueAsString(listResp.getBody());
        assertFalse(serialized.contains(SECRET), "Plugin settings must not appear in the admin response");
        assertFalse(serialized.contains("ldaps://directory.example.com"), "Plugin endpoints do not belong in the admin response");
        var view = listResp.getBody().getData().getFirst();
        assertEquals("example-directory", view.id());
        assertEquals("READY", view.status());
        assertNotNull(view.jarName());
        assertEquals("1", view.declaredApiVersion());
        assertEquals("run-1", view.latestRun().runId());

        var previewResp = controller.previewDirectory("example-directory");
        assertEquals(200, previewResp.getStatusCode().value());

        var conflictResp = controller.syncDirectory("example-directory");
        assertEquals(409, conflictResp.getStatusCode().value());

        var notFoundResp = controller.listDirectoryRuns("missing-plugin", 20);
        assertEquals(404, notFoundResp.getStatusCode().value());
    }
}
