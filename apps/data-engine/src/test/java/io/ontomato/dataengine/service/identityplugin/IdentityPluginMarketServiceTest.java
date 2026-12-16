package io.ontomato.dataengine.service.identityplugin;

import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.DIRECTORY;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.PASSWORD;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.REDIRECT;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.controller.sys.MarketIdentityPluginController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.identity.spi.IdentityPluginApi;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.productstorage.MarketInstallationController;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.PackageFacts;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.AdoptInput;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.AdoptPreflightInput;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.PreflightInput;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.SaveInput;
import io.ontomato.dataengine.util.SystemUtils;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.jar.Attributes;
import java.util.jar.JarEntry;
import java.util.jar.JarOutputStream;
import java.util.jar.Manifest;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class IdentityPluginMarketServiceTest {
    @TempDir Path tempDir;

    @Test
    void reportsTwoColumnStartupAndPendingRestartFactsWithoutMaskingFailures() throws Exception {
        Path root = tempDir.resolve("identity-plugins");
        // 1. Loaded plugin with ontoplato-market.json
        IdentityPluginTestJar.install(root, "corp-ldap", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
        String ldapChecksum = MarketPluginDirectory.computePayloadChecksum(root.resolve("corp-ldap"));
        Files.writeString(root.resolve("corp-ldap/ontoplato-market.json"), """
                {"id":"example:identity-plugin:corp-ldap","version":"1.2.0","checksum":"%s","title":"Corp LDAP"}
                """.formatted(ldapChecksum));

        // 2. Unconfigured plugin on disk
        IdentityPluginTestJar.install(root, "unconfigured-sso", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);

        // 3. Incompatible SPI plugin at startup (API v2 vs expected v1)
        IdentityPluginTestJar.install(root, "broken-spi", IdentityPluginApi.VERSION + 1, IdentityPluginTestJar.Provider.class);

        var ldapConfig = new IdentityPluginConfig("corp-ldap", true, 10, Set.of(PASSWORD),
                Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults(), Map.of());
        var missingConfig = new IdentityPluginConfig("missing-plugin", true, 20, Set.of(REDIRECT),
                Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults(), Map.of());

        try (var registry = new IdentityPluginRegistry(List.of(ldapConfig, missingConfig), root, null, "")) {
            Map<String, PluginRuntimeStatus> byId = toMap(registry.runtimeStatuses());

            // Loaded and unchanged on disk -> runtimeStatus=loaded, pendingStatus=active
            var ldap = byId.get("corp-ldap");
            assertEquals("loaded", ldap.runtimeStatus());
            assertEquals("1.2.0", ldap.loadedVersion());
            assertEquals(ldapChecksum, ldap.loadedChecksum());
            assertEquals("example:identity-plugin:corp-ldap", ldap.loadedMarketId());
            assertEquals("active", ldap.pendingStatus());
            assertFalse(ldap.restartRequired());

            // Unconfigured and unchanged -> runtimeStatus=unconfigured, pendingStatus=active
            var unconf = byId.get("unconfigured-sso");
            assertEquals("unconfigured", unconf.runtimeStatus());
            assertEquals("active", unconf.pendingStatus());
            assertFalse(unconf.restartRequired());

            // Startup failed on THIS exact directory -> MUST show failed + pendingStatus=active (never masked as pending restart!)
            var broken = byId.get("broken-spi");
            assertEquals("failed", broken.runtimeStatus());
            assertEquals("INCOMPATIBLE", broken.nativeStatus());
            assertEquals(String.valueOf(IdentityPluginApi.VERSION + 1), broken.declaredApiVersion());
            assertEquals(IdentityPluginApi.VERSION, broken.expectedApiVersion());
            assertTrue(broken.failureReason().contains("Incompatible identity API version"), broken.failureReason());
            assertEquals("active", broken.pendingStatus());
            assertFalse(broken.restartRequired());

            // Configured in YAML but missing on disk -> not_found + active
            var missing = byId.get("missing-plugin");
            assertEquals("not_found", missing.runtimeStatus());
            assertEquals("active", missing.pendingStatus());
            assertFalse(missing.diskPresent());

            // Now simulate installing a brand-new plugin on disk after startup -> not_found + pending_enable
            IdentityPluginTestJar.install(root, "fresh-wecom", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
            var fresh = registry.runtimeStatus("fresh-wecom");
            assertEquals("not_found", fresh.runtimeStatus());
            assertEquals("pending_enable", fresh.pendingStatus());
            assertTrue(fresh.restartRequired());
            assertTrue(fresh.diskPresent());

            // Simulate replacing corp-ldap on disk after startup -> still loaded 1.2.0 + pending_replace
            Files.writeString(root.resolve("corp-ldap/extra-dep.jar"), "new-bytes");
            Files.writeString(root.resolve("corp-ldap/ontoplato-market.json"), """
                    {"id":"example:identity-plugin:corp-ldap","version":"1.3.0","title":"Corp LDAP"}
                    """);
            var replaced = registry.runtimeStatus("corp-ldap");
            assertEquals("loaded", replaced.runtimeStatus());
            assertEquals("1.2.0", replaced.loadedVersion());
            assertEquals(ldapChecksum, replaced.loadedChecksum());
            assertEquals("pending_replace", replaced.pendingStatus());
            assertEquals("1.3.0", replaced.diskVersion());
            assertTrue(replaced.restartRequired());

            // Simulate replacing broken-spi with a fixed v1 JAR on disk -> startup still failed, disk now differs -> pending_replace
            IdentityPluginTestJar.install(root, "broken-spi", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
            var fixedPending = registry.runtimeStatus("broken-spi");
            assertEquals("failed", fixedPending.runtimeStatus());
            assertEquals("pending_replace", fixedPending.pendingStatus());
            assertTrue(fixedPending.restartRequired());

            // Simulate removing corp-ldap from disk -> still loaded in JVM + pending_remove
            MarketPluginDirectory.deleteRecursivelyQuietly(root.resolve("corp-ldap"));
            var removed = registry.runtimeStatus("corp-ldap");
            assertEquals("loaded", removed.runtimeStatus());
            assertEquals("1.2.0", removed.loadedVersion());
            assertEquals("pending_remove", removed.pendingStatus());
            assertFalse(removed.diskPresent());
            assertTrue(removed.restartRequired());
        }
    }

    @Test
    void preflightsSavesBlocksUninstallWhileInUseAndDeletesCleanly() throws Exception {
        Path root = tempDir.resolve("identity-plugins");
        Path yamlFile = tempDir.resolve("identity-plugins.yaml");
        String initialYaml = """
                plugins:
                  - id: corp-sso
                    enabled: true
                    order: 10
                    allowedCapabilities: [redirect, directory]
                    directoryPolicy:
                      cron: "0 0 2 * * *"
                      targetDomainIds: ["domain-a"]
                    settings:
                      clientSecret: "${SSO_SECRET}"
                """;
        Files.writeString(yamlFile, initialYaml);

        var store = inMemoryStore();
        try (var registry = new IdentityPluginRegistry(List.of(), root, yamlFile, "")) {
            var service = new IdentityPluginMarketService(registry, store);

            byte[] validJar = buildIdentityJar(IdentityPluginApi.VERSION, "1.0.0", IdentityPluginTestJar.Provider.class);
            Map<String, byte[]> files = Map.of("corp-sso.jar", validJar);
            String checksum = MarketPluginDirectory.computePayloadChecksum(files);

            // Reject invalid plugin ID (path traversal)
            var badId = service.preflight(new PreflightInput("../escape", "example:identity-plugin:escape", "1.0.0", checksum, null), files);
            assertFalse(badId.issues().isEmpty());
            assertEquals("IDENTITY_PLUGIN_ID_INVALID", badId.issues().getFirst().code());

            // Reject incompatible SPI version with explicit version diff
            byte[] v2Jar = buildIdentityJar(IdentityPluginApi.VERSION + 1, "2.0.0", IdentityPluginTestJar.Provider.class);
            Map<String, byte[]> v2Files = Map.of("corp-sso.jar", v2Jar);
            String v2Checksum = MarketPluginDirectory.computePayloadChecksum(v2Files);
            var badSpi = service.preflight(new PreflightInput("corp-sso", "example:identity-plugin:corp-sso", "2.0.0", v2Checksum, null), v2Files);
            assertEquals("IDENTITY_PLUGIN_INCOMPATIBLE_API", badSpi.issues().getFirst().code());
            assertTrue(badSpi.issues().getFirst().message().contains("2") && badSpi.issues().getFirst().message().contains("1"));

            // Valid preflight detects YAML config without writing anything
            var okPreflight = service.preflight(new PreflightInput("corp-sso", "example:identity-plugin:corp-sso", "1.0.0", checksum, null), files);
            assertTrue(okPreflight.issues().isEmpty(), okPreflight.issues().toString());
            assertTrue(okPreflight.configuredInYaml());
            assertEquals(List.of("directory", "redirect"), okPreflight.configuredCapabilities());
            assertFalse(Files.exists(root.resolve("corp-sso")));

            // Save writes directory + ontoplato-market.json, preserves identity-plugins.yaml verbatim
            UUID instanceId = UUID.randomUUID();
            String manifestJson = """
                    {"id":"example:identity-plugin:corp-sso","kind":"identity-plugin","version":"1.0.0","checksum":"%s"}
                    """.formatted(checksum);
            var artifact = new PackageFacts(instanceId, "example:identity-plugin:corp-sso", "Corp SSO", "1.0.0",
                    "^5.0.0", checksum, "public", "file", Map.of());
            var saved = service.marketSave(new SaveInput("corp-sso", manifestJson, false, artifact), files);
            assertTrue(saved.restartRequired());
            assertEquals("pending_enable", saved.runtime().pendingStatus());
            assertTrue(Files.isRegularFile(root.resolve("corp-sso/corp-sso.jar")));
            assertTrue(Files.isRegularFile(root.resolve("corp-sso/ontoplato-market.json")));
            assertEquals(initialYaml, Files.readString(yamlFile));

            // Slot conflict: a different market ID targeting the same pluginId must be rejected
            var conflict = service.preflight(new PreflightInput("corp-sso", "other:identity-plugin:corp-sso", "1.0.0", checksum, null), files);
            assertEquals("MARKET_SLOT_CONFLICT", conflict.issues().getFirst().code());

            // Uninstall is BLOCKED while enabled in identity-plugins.yaml (lists redirect callback + directory sync)
            var uninstallBlocked = service.preflightUninstall(instanceId);
            assertEquals(2, uninstallBlocked.issues().size());
            assertTrue(uninstallBlocked.issues().stream().anyMatch(i -> i.message().contains("/sso/identity-plugins/corp-sso/callback")));
            assertTrue(uninstallBlocked.issues().stream().anyMatch(i -> i.message().contains("directory synchronization") && i.message().contains("domain-a")));
            assertThrows(IdentityPluginMarketService.Failure.class, () -> service.marketDelete(instanceId));
            assertTrue(Files.isDirectory(root.resolve("corp-sso")));

            // Disable in identity-plugins.yaml -> uninstall now succeeds and preserves identity-plugins.yaml
            String disabledYaml = initialYaml.replace("enabled: true", "enabled: false");
            Files.writeString(yamlFile, disabledYaml);
            var uninstallReady = service.preflightUninstall(instanceId);
            assertTrue(uninstallReady.issues().isEmpty(), uninstallReady.issues().toString());
            service.marketDelete(instanceId);
            assertFalse(Files.exists(root.resolve("corp-sso")));
            assertEquals(disabledYaml, Files.readString(yamlFile));
            assertTrue(store.list(null).isEmpty());
        }
    }

    @Test
    void listsAndAdoptsPreexistingIdentityPluginInPlace() throws Exception {
        Path root = tempDir.resolve("identity-plugins");
        IdentityPluginTestJar.install(root, "standard-ldap", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
        String checksum = MarketPluginDirectory.computePayloadChecksum(root.resolve("standard-ldap"));

        var store = inMemoryStore();
        try (var registry = new IdentityPluginRegistry(List.of(), root, null, "")) {
            var service = new IdentityPluginMarketService(registry, store);

            var adoptable = service.listAdoptable();
            assertEquals(1, adoptable.size());
            assertEquals("standard-ldap", adoptable.getFirst().assetId());
            assertEquals(checksum, adoptable.getFirst().digest());
            assertTrue(adoptable.getFirst().spiCompatible());

            // Checksum mismatch blocks adoption
            var badCheck = service.preflightAdopt(new AdoptPreflightInput(
                    "standard-ldap", "example:identity-plugin:standard-ldap", "1.0.0", "sha256:" + "0".repeat(64)));
            assertFalse(badCheck.issues().isEmpty());
            assertEquals("MARKET_ADOPT_MISMATCH", badCheck.issues().getFirst().code());

            // Valid adoption writes deployment record without modifying on-disk directory
            UUID instanceId = UUID.randomUUID();
            var artifact = new PackageFacts(instanceId, "example:identity-plugin:standard-ldap", "Standard LDAP",
                    "1.0.0", "^5.0.0", checksum, "public", "file", Map.of());
            Installation adopted = service.marketAdopt(new AdoptInput("standard-ldap", checksum, artifact));
            assertNull(adopted.domainId());
            assertEquals("IDENTITY_PLUGIN", adopted.facts().products().getFirst().kind());
            assertEquals("standard-ldap", adopted.facts().products().getFirst().id());
            assertFalse(Files.exists(root.resolve("standard-ldap/ontoplato-market.json")));
            assertTrue(service.listAdoptable().isEmpty());
        }
    }

    @Test
    void controllerEnforcesDomainlessSuperAdminAndRejectsPreviewAndAgentCalls() throws Exception {
        var identity = mock(SaTokenIdentityService.class);
        var authorization = mock(AuthorizationService.class);
        var user = mock(User.class);
        var management = new ManagementRequestAccess(
                identity, authorization, new ManagementOperations(List.of(
                        () -> List.of(
                                new ManagementOperations.Operation(MarketInstallationController.READ, "Read", ManagementOperations.Access.READ),
                                new ManagementOperations.Operation(MarketInstallationController.CHANGE, "Change", ManagementOperations.Access.CHANGE)))));
        var service = mock(IdentityPluginMarketService.class);
        when(service.runtimeReport()).thenReturn(new IdentityPluginMarketService.RuntimeReport(IdentityPluginApi.VERSION, List.of()));

        String token = "svc-token";
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new MarketIdentityPluginController(
                new WorkbenchServiceAuthentication(token), identity, management, service, new ObjectMapper()))
                .setControllerAdvice(new BaseControllerAdvice())
                .build();

        // Domainless superAdmin succeeds
        when(user.getId()).thenReturn(SystemUtils.SUPER_ADMIN);
        when(user.getDomainId()).thenReturn(null);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        mvc.perform(post("/internal/platform/identity-plugins/market/runtime")
                        .header(WorkbenchServiceAuthentication.HEADER, token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.expectedApiVersion").value(IdentityPluginApi.VERSION));

        // Preview rejected
        mvc.perform(post("/internal/platform/identity-plugins/market/runtime")
                        .header(WorkbenchServiceAuthentication.HEADER, token)
                        .header(PreviewExecution.HEADER, "preview"))
                .andExpect(status().isUnprocessableEntity());

        // Agent execution rejected
        mvc.perform(post("/internal/platform/identity-plugins/market/runtime")
                        .header(WorkbenchServiceAuthentication.HEADER, token)
                        .header(OntologyAgentAccess.AGENT_EXECUTION_HEADER, "1"))
                .andExpect(status().isForbidden());

        // Domain user rejected even with market.read
        when(user.getId()).thenReturn("domain-admin");
        when(user.getDomainId()).thenReturn("domain-a");
        var subject = mock(AuthorizationService.SubjectContext.class);
        when(authorization.resolveSubject(any())).thenReturn(subject);
        when(authorization.decide(subject, new AuthorizationService.Management(MarketInstallationController.READ)))
                .thenReturn(new AuthorizationService.Decision(true, null, null));
        mvc.perform(post("/internal/platform/identity-plugins/market/runtime")
                        .header(WorkbenchServiceAuthentication.HEADER, token))
                .andExpect(status().isForbidden());
    }

    private static Map<String, PluginRuntimeStatus> toMap(List<PluginRuntimeStatus> list) {
        Map<String, PluginRuntimeStatus> map = new LinkedHashMap<>();
        for (PluginRuntimeStatus item : list) {
            map.put(item.pluginId(), item);
        }
        return map;
    }

    private static byte[] buildIdentityJar(int apiVersion, String implVersion, Class<?> provider) throws IOException {
        Manifest manifest = new Manifest();
        manifest.getMainAttributes().put(Attributes.Name.MANIFEST_VERSION, "1.0");
        manifest.getMainAttributes().putValue(IdentityPluginApi.MANIFEST_HEADER, Integer.toString(apiVersion));
        if (implVersion != null) {
            manifest.getMainAttributes().put(Attributes.Name.IMPLEMENTATION_VERSION, implVersion);
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (var archive = new JarOutputStream(out, manifest)) {
            archive.putNextEntry(new JarEntry(IdentityPluginApi.SERVICE_RESOURCE));
            archive.write(provider.getName().getBytes(StandardCharsets.UTF_8));
            archive.closeEntry();
            addClass(archive, provider);
        }
        return out.toByteArray();
    }

    private static void addClass(JarOutputStream archive, Class<?> type) throws IOException {
        String resource = type.getName().replace('.', '/') + ".class";
        archive.putNextEntry(new JarEntry(resource));
        try (var bytecode = type.getClassLoader().getResourceAsStream(resource)) {
            bytecode.transferTo(archive);
        }
        archive.closeEntry();
        for (Class<?> inner : type.getDeclaredClasses()) {
            addClass(archive, inner);
        }
    }

    private static MarketInstallationStore inMemoryStore() {
        Map<UUID, Installation> db = new ConcurrentHashMap<>();
        MarketInstallationStore store = mock(MarketInstallationStore.class);
        when(store.create(any())).thenAnswer(inv -> {
            Installation inst = inv.getArgument(0);
            db.put(inst.instanceId(), inst);
            return inst;
        });
        when(store.update(any())).thenAnswer(inv -> {
            Installation inst = inv.getArgument(0);
            db.put(inst.instanceId(), inst);
            return inst;
        });
        when(store.get(any(), any())).thenAnswer(inv -> {
            UUID id = inv.getArgument(1);
            Installation inst = db.get(id);
            if (inst == null) throw new IllegalStateException("Not found: " + id);
            return inst;
        });
        when(store.list(any())).thenAnswer(inv -> List.copyOf(db.values()));
        when(store.findByProduct(any(), any(), any())).thenAnswer(inv -> {
            String kind = inv.getArgument(1);
            String prodId = inv.getArgument(2);
            return db.values().stream()
                    .filter(i -> i.facts().products().stream().anyMatch(
                            p -> kind.equals(p.kind()) && prodId.equals(p.id()) && "installed".equals(p.ownership())))
                    .toList();
        });
        when(store.findByMarketId(any(), any())).thenAnswer(inv -> {
            String marketId = inv.getArgument(1);
            return db.values().stream().filter(i -> marketId.equals(i.facts().id())).toList();
        });
        org.mockito.Mockito.doAnswer(inv -> {
            db.remove(inv.getArgument(1));
            return null;
        }).when(store).delete(any(), any());
        return store;
    }
}
