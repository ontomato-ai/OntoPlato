package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.Supplier;

import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.core.LogEvent;
import org.apache.logging.log4j.core.Logger;
import org.apache.logging.log4j.core.appender.AbstractAppender;
import org.apache.logging.log4j.core.config.Property;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.support.TransactionTemplate;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.controller.sys.IdentityPluginAdminController;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.IdentityPluginSyncRunDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.identity.spi.IdentityPluginApi;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.DirectorySyncReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.SyncRunRecord;
import io.ontomato.dataengine.service.sys.impl.DomainIdentityContractTest;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.OrganizationSvcImpl;
import io.ontomato.dataengine.service.sys.impl.RoleSvcImpl;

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

    @Test
    @SuppressWarnings("unchecked")
    void adminPreviewSyncAndRunsReturnClassAndBoundedPluginReasonAndWriteServerLog() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        f.login("superAdmin", null);

        String pluginReason = "Visible scope contains a member without any visible department";
        Supplier<RuntimeException> failReason = () -> new IllegalStateException(pluginReason);
        Supplier<RuntimeException> failNull = () -> new IllegalStateException();
        Supplier<RuntimeException> failLong = () -> new IllegalStateException("long-err-" + "z".repeat(700) + "-END");

        IdentityPluginConfig wecom = new IdentityPluginConfig("wecom-test", true, 1,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, false),
                Map.of("directoryFailure", failReason));
        IdentityPluginConfig blank = new IdentityPluginConfig("wecom-blank", true, 2,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, false),
                Map.of("directoryFailure", failNull));
        IdentityPluginConfig overlong = new IdentityPluginConfig("wecom-long", true, 3,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, false),
                Map.of("directoryFailure", failLong));
        IdentityPluginConfig createFail = new IdentityPluginConfig("wecom-create-fail", true, 4,
                Set.of(Capability.DIRECTORY), Timeouts.defaults(), AuthPolicy.defaults(),
                new DirectoryPolicy("-", Set.of("A"), false, false),
                Map.of("createFailure", (Supplier<RuntimeException>) () -> new IllegalStateException("corpId missing in settings")));

        IdentityPluginTestJar.install(root, wecom.id(), 1, IdentityPluginTestJar.Provider.class);
        IdentityPluginTestJar.install(root, blank.id(), 1, IdentityPluginTestJar.Provider.class);
        IdentityPluginTestJar.install(root, overlong.id(), 1, IdentityPluginTestJar.Provider.class);
        IdentityPluginTestJar.install(root, createFail.id(), 1, IdentityPluginTestJar.Provider.class);

        List<String> logged = new CopyOnWriteArrayList<>();
        Logger rootLogger = (Logger) LogManager.getRootLogger();
        String runtimeLoggerName = IdentityPluginRuntime.class.getName();
        AbstractAppender appender = new AbstractAppender("test-admin-plugin-log", null, null, true, Property.EMPTY_ARRAY) {
            @Override
            public void append(LogEvent event) {
                if (runtimeLoggerName.equals(event.getLoggerName())) {
                    logged.add(event.getMessage().getFormattedMessage());
                }
            }
        };
        appender.start();
        rootLogger.addAppender(appender);

        try (IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(wecom, blank, overlong, createFail), root, "")) {
            List<SyncRunRecord> persisted = new ArrayList<>();
            IdentityPluginSyncRunDao runDao = mock(IdentityPluginSyncRunDao.class);
            ArgumentCaptor<SyncRunRecord> savedCaptor = ArgumentCaptor.forClass(SyncRunRecord.class);
            org.mockito.Mockito.doAnswer(inv -> {
                persisted.add(inv.getArgument(0));
                return null;
            }).when(runDao).save(savedCaptor.capture());
            when(runDao.findRecentByPlugin("wecom-test", 20)).thenAnswer(inv -> List.copyOf(persisted));

            OrganizationSvcImpl orgSvc = readField(f, "organization");
            DomainMembershipSvc memberships = readField(f, "memberships");
            SysDomainMembershipDao memberDao = readField(f, "memberDao");
            RoleSvcImpl roleSvc = readField(f, "roleSvc");
            DirectorySyncEngine engine = new DirectorySyncEngine(
                    registry,
                    new ExternalIdentityResolver(f.userDao, memberDao, memberships, roleSvc),
                    f.userDao, f.userSvc, orgSvc, mock(PlatformEvents.class),
                    new TransactionTemplate(new org.springframework.transaction.support.AbstractPlatformTransactionManager() {
                        @Override protected Object doGetTransaction() { return new Object(); }
                        @Override protected void doBegin(Object t, org.springframework.transaction.TransactionDefinition d) {}
                        @Override protected void doCommit(org.springframework.transaction.support.DefaultTransactionStatus s) {}
                        @Override protected void doRollback(org.springframework.transaction.support.DefaultTransactionStatus s) {}
                    }),
                    null, runDao, Clock.fixed(Instant.parse("2026-12-04T00:00:00Z"), ZoneOffset.UTC));
            IdentityPluginAdminController controller = new IdentityPluginAdminController(registry, engine, runDao);
            MockMvc mvc = MockMvcBuilders.standaloneSetup(controller)
                    .setMessageConverters(new MappingJackson2HttpMessageConverter())
                    .build();

            String expected = "Identity plugin [wecom-test] readDirectory failed (IllegalStateException): " + pluginReason;

            mvc.perform(post("/platform/identity-plugins/wecom-test/directory/preview"))
                    .andExpect(status().isBadGateway())
                    .andExpect(jsonPath("$.success").value(false))
                    .andExpect(jsonPath("$.code").value("PLUGIN_CALL_FAILED"))
                    .andExpect(jsonPath("$.message").value(expected));

            mvc.perform(post("/platform/identity-plugins/wecom-test/directory/sync"))
                    .andExpect(status().isBadGateway())
                    .andExpect(jsonPath("$.success").value(false))
                    .andExpect(jsonPath("$.code").value("PLUGIN_CALL_FAILED"))
                    .andExpect(jsonPath("$.message").value(expected));

            // Persisted run history carries the same operator reason through HTTP serialization.
            assertEquals(2, persisted.size());
            mvc.perform(get("/platform/identity-plugins/wecom-test/directory/runs"))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data[0].errorCode").value("PLUGIN_CALL_FAILED"))
                    .andExpect(jsonPath("$.data[0].errorMessage").value(expected));

            // Startup failure reason is exposed via admin list endpoint.
            mvc.perform(get("/platform/identity-plugins"))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data[3].id").value("wecom-create-fail"))
                    .andExpect(jsonPath("$.data[3].status").value("FAILED"))
                    .andExpect(jsonPath("$.data[3].lastError").value(
                            "Identity plugin [wecom-create-fail] create failed (IllegalStateException): corpId missing in settings"));

            // Empty exception message keeps class name without trailing colon.
            mvc.perform(post("/platform/identity-plugins/wecom-blank/directory/preview"))
                    .andExpect(status().isBadGateway())
                    .andExpect(jsonPath("$.message").value(
                            "Identity plugin [wecom-blank] readDirectory failed (IllegalStateException)"));

            // Overlong exception message is truncated with ellipsis.
            String longBody = mvc.perform(post("/platform/identity-plugins/wecom-long/directory/preview"))
                    .andExpect(status().isBadGateway())
                    .andReturn().getResponse().getContentAsString();
            String longMsg = JSON.readTree(longBody).get("message").asText();
            assertTrue(longMsg.startsWith("Identity plugin [wecom-long] readDirectory failed (IllegalStateException): long-err-"));
            assertTrue(longMsg.endsWith("..."));
            assertFalse(longMsg.contains("-END"));

            // Server log recorded the plugin failure reason.
            assertTrue(logged.contains(expected), "Expected server log entry not found: " + logged);
        } finally {
            rootLogger.removeAppender(appender);
            appender.stop();
        }
    }

    @Test
    void listsPendingEnablePluginsInstalledOnDiskAfterStartup() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        f.login("superAdmin", null);

        try (IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(), root, "")) {
            IdentityPluginAdminController controller = new IdentityPluginAdminController(
                    registry, mock(DirectorySyncEngine.class), null);

            assertTrue(controller.listPlugins().getBody().getData().isEmpty());

            // Simulate market installation on disk after data-engine started
            IdentityPluginTestJar.install(root, "fresh-wecom", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
            String checksum = MarketPluginDirectory.computePayloadChecksum(root.resolve("fresh-wecom"));
            Files.writeString(root.resolve("fresh-wecom/ontoplato-market.json"), """
                    {"id":"example:identity-plugin:fresh-wecom","version":"1.4.0","platformRange":"^5.0.0","sourceLevel":"public","checksum":"%s"}
                    """.formatted(checksum));

            var resp = controller.listPlugins();
            assertEquals(200, resp.getStatusCode().value());
            var views = resp.getBody().getData();
            assertEquals(1, views.size());
            var view = views.getFirst();
            assertEquals("fresh-wecom", view.id());
            assertFalse(view.enabled());
            assertEquals("NOT_FOUND", view.status());
            assertEquals("pending_enable", view.pendingStatus());
            assertEquals("fresh-wecom", view.pluginDir());
            assertNotNull(view.jarName());
            assertEquals(String.valueOf(IdentityPluginApi.VERSION), view.declaredApiVersion());
            assertEquals(IdentityPluginApi.VERSION, view.expectedApiVersion());
            assertEquals("1.4.0", view.artifactVersion());
            assertEquals(checksum, view.artifactChecksum());
            assertTrue(view.effectiveCapabilities().isEmpty());
            assertNull(view.authPolicy());
            assertNull(view.directoryPolicy());
        }
    }

    @SuppressWarnings("unchecked")
    private static <T> T readField(Object target, String name) {
        try {
            var field = target.getClass().getDeclaredField(name);
            field.setAccessible(true);
            return (T) field.get(target);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }
}
