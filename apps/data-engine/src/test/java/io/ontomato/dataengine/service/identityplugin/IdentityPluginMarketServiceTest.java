package io.ontomato.dataengine.service.identityplugin;

import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.PASSWORD;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.REDIRECT;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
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
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginFailure;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.productstorage.MarketInstallationController;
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
import java.util.jar.Attributes;
import java.util.jar.JarEntry;
import java.util.jar.JarOutputStream;
import java.util.jar.Manifest;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class IdentityPluginMarketServiceTest {
    @TempDir Path tempDir;

    @Test
    void reportsTwoColumnStartupAndPendingRestartFactsIncludingDiskManifestMetadata() throws Exception {
        Path root = tempDir.resolve("identity-plugins");
        IdentityPluginTestJar.install(root, "corp-ldap", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
        String ldapChecksum = MarketPluginDirectory.computePayloadChecksum(root.resolve("corp-ldap"));
        Files.writeString(root.resolve("corp-ldap/ontoplato-market.json"), """
                {"id":"example:identity-plugin:corp-ldap","version":"1.2.0","checksum":"%s","title":"Corp LDAP","platformRange":"^5.0.0","sourceLevel":"public","provides":["password"]}
                """.formatted(ldapChecksum));

        IdentityPluginTestJar.install(root, "unconfigured-sso", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
        IdentityPluginTestJar.install(root, "broken-spi", IdentityPluginApi.VERSION + 1, IdentityPluginTestJar.Provider.class);

        var ldapConfig = new IdentityPluginConfig("corp-ldap", true, 10, Set.of(PASSWORD),
                Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults(), Map.of());
        var missingConfig = new IdentityPluginConfig("missing-plugin", true, 20, Set.of(REDIRECT),
                Timeouts.defaults(), AuthPolicy.defaults(), DirectoryPolicy.defaults(), Map.of());

        try (var registry = new IdentityPluginRegistry(List.of(ldapConfig, missingConfig), root, null, "")) {
            Map<String, PluginRuntimeStatus> byId = toMap(registry.runtimeStatuses());

            var ldap = byId.get("corp-ldap");
            assertEquals("loaded", ldap.runtimeStatus());
            assertEquals("1.2.0", ldap.loadedVersion());
            assertEquals(ldapChecksum, ldap.loadedChecksum());
            assertEquals("example:identity-plugin:corp-ldap", ldap.loadedMarketId());
            assertEquals("Corp LDAP", ldap.diskTitle());
            assertEquals("^5.0.0", ldap.diskPlatformRange());
            assertEquals("public", ldap.diskSourceLevel());
            assertEquals(List.of("password"), ldap.diskProvides());
            assertEquals("active", ldap.pendingStatus());
            assertFalse(ldap.restartRequired());

            var unconf = byId.get("unconfigured-sso");
            assertEquals("unconfigured", unconf.runtimeStatus());
            assertEquals("active", unconf.pendingStatus());
            assertFalse(unconf.restartRequired());

            var broken = byId.get("broken-spi");
            assertEquals("failed", broken.runtimeStatus());
            assertEquals("INCOMPATIBLE", broken.nativeStatus());
            assertEquals(String.valueOf(IdentityPluginApi.VERSION + 1), broken.declaredApiVersion());
            assertEquals(IdentityPluginApi.VERSION, broken.expectedApiVersion());
            assertTrue(broken.failureReason().contains("Incompatible identity API version"), broken.failureReason());
            assertEquals("active", broken.pendingStatus());
            assertFalse(broken.restartRequired());

            var missing = byId.get("missing-plugin");
            assertEquals("not_found", missing.runtimeStatus());
            assertEquals("active", missing.pendingStatus());
            assertFalse(missing.diskPresent());

            // Newly installed on disk after startup -> not_found + pending_enable
            IdentityPluginTestJar.install(root, "fresh-wecom", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
            var fresh = registry.runtimeStatus("fresh-wecom");
            assertEquals("not_found", fresh.runtimeStatus());
            assertEquals("pending_enable", fresh.pendingStatus());
            assertTrue(fresh.restartRequired());
            assertTrue(fresh.diskPresent());

            // Replaced on disk after startup with v2 JAR (API 2) -> running column stays v1/API 1 while diskDeclaredApiVersion is API 2
            Files.write(root.resolve("corp-ldap/corp-ldap.jar"),
                    buildIdentityJar(IdentityPluginApi.VERSION + 1, "1.3.0", IdentityPluginTestJar.Provider.class));
            String replacedChecksum = MarketPluginDirectory.computePayloadChecksum(root.resolve("corp-ldap"));
            Files.writeString(root.resolve("corp-ldap/ontoplato-market.json"), """
                    {"id":"example:identity-plugin:corp-ldap","version":"1.3.0","checksum":"%s","title":"Corp LDAP","platformRange":"^5.0.0","sourceLevel":"public"}
                    """.formatted(replacedChecksum));
            var replaced = registry.runtimeStatus("corp-ldap");
            assertEquals("loaded", replaced.runtimeStatus());
            assertEquals("1.2.0", replaced.loadedVersion());
            assertEquals(String.valueOf(IdentityPluginApi.VERSION), replaced.declaredApiVersion());
            assertEquals(String.valueOf(IdentityPluginApi.VERSION + 1), replaced.diskDeclaredApiVersion());
            assertEquals("pending_replace", replaced.pendingStatus());
            assertEquals("1.3.0", replaced.diskVersion());
            assertTrue(replaced.restartRequired());

            // Replaced on disk with a JAR missing OntoPlato-Identity-Api-Version header -> startup stays "1", disk marks missing
            Files.write(root.resolve("corp-ldap/corp-ldap.jar"),
                    buildIdentityJarMissingApiHeader(IdentityPluginTestJar.Provider.class));
            var missingHeader = registry.runtimeStatus("corp-ldap");
            assertEquals(String.valueOf(IdentityPluginApi.VERSION), missingHeader.declaredApiVersion());
            assertNull(missingHeader.diskDeclaredApiVersion());
            assertEquals(List.of(), missingHeader.diskDeclaredApiVersions());
            assertEquals(Boolean.TRUE, missingHeader.diskMissingApiVersionHeader());

            // Replaced broken-spi with a fixed v1 JAR -> pending_replace
            IdentityPluginTestJar.install(root, "broken-spi", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
            var fixedPending = registry.runtimeStatus("broken-spi");
            assertEquals("failed", fixedPending.runtimeStatus());
            assertEquals("pending_replace", fixedPending.pendingStatus());
            assertTrue(fixedPending.restartRequired());

            // Removed from disk -> still loaded in JVM + pending_remove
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
    void preflightsSavesUpgradesBlocksUninstallWhileInUseAndDeletesOnDisk() throws Exception {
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

        try (var registry = new IdentityPluginRegistry(List.of(), root, yamlFile, "")) {
            var service = new IdentityPluginMarketService(registry);

            byte[] validJar = buildIdentityJar(IdentityPluginApi.VERSION, "1.0.0", IdentityPluginTestJar.Provider.class);
            Map<String, byte[]> files = Map.of("corp-sso.jar", validJar);
            String checksum = MarketPluginDirectory.computePayloadChecksum(files);

            // Reject invalid plugin ID (path traversal)
            var badId = service.preflight(new PreflightInput("../escape", "example:identity-plugin:escape", "1.0.0", checksum, false), files);
            assertEquals("IDENTITY_PLUGIN_ID_INVALID", badId.issues().getFirst().code());

            // Reject incompatible SPI version
            byte[] v2Jar = buildIdentityJar(IdentityPluginApi.VERSION + 1, "2.0.0", IdentityPluginTestJar.Provider.class);
            Map<String, byte[]> v2Files = Map.of("corp-sso.jar", v2Jar);
            String v2Checksum = MarketPluginDirectory.computePayloadChecksum(v2Files);
            var badSpi = service.preflight(new PreflightInput("corp-sso", "example:identity-plugin:corp-sso", "2.0.0", v2Checksum, false), v2Files);
            assertEquals("IDENTITY_PLUGIN_INCOMPATIBLE_API", badSpi.issues().getFirst().code());

            // Valid preflight detects YAML config without writing anything
            var okPreflight = service.preflight(new PreflightInput("corp-sso", "example:identity-plugin:corp-sso", "1.0.0", checksum, false), files);
            assertTrue(okPreflight.issues().isEmpty(), okPreflight.issues().toString());
            assertTrue(okPreflight.configuredInYaml());
            assertEquals(List.of("directory", "redirect"), okPreflight.configuredCapabilities());
            assertEquals("IDENTITY_PLUGIN_CONFIG_PRESERVED", okPreflight.impacts().getFirst().code());
            assertFalse(Files.exists(root.resolve("corp-sso")));

            // Save writes directory + ontoplato-market.json, preserves identity-plugins.yaml verbatim
            String manifestJson = """
                    {"id":"example:identity-plugin:corp-sso","kind":"identity-plugin","version":"1.0.0","platformRange":"^5.0.0","sourceLevel":"public","title":"Corp SSO","checksum":"%s"}
                    """.formatted(checksum);
            var saved = service.marketSave(new SaveInput(
                    "corp-sso", "example:identity-plugin:corp-sso", "1.0.0", checksum, manifestJson, false), files);
            assertTrue(saved.restartRequired());
            assertEquals("pending_enable", saved.runtime().pendingStatus());
            assertEquals("example:identity-plugin:corp-sso", saved.runtime().diskMarketId());
            assertEquals("Corp SSO", saved.runtime().diskTitle());
            assertEquals("^5.0.0", saved.runtime().diskPlatformRange());
            assertEquals("public", saved.runtime().diskSourceLevel());
            assertTrue(Files.isRegularFile(root.resolve("corp-sso/corp-sso.jar")));
            assertTrue(Files.isRegularFile(root.resolve("corp-sso/ontoplato-market.json")));
            assertEquals(initialYaml, Files.readString(yamlFile));

            // Duplicate new install for the same marketId -> MARKET_ALREADY_INSTALLED
            var dupFailure = assertThrows(PluginFailure.class, () -> service.marketSave(new SaveInput(
                    "corp-sso", "example:identity-plugin:corp-sso", "1.0.0", checksum, manifestJson, false), files));
            assertEquals("MARKET_ALREADY_INSTALLED", dupFailure.code);

            // Different market ID targeting the same pluginId -> MARKET_SLOT_CONFLICT with structured params
            var conflict = service.preflight(new PreflightInput("corp-sso", "other:identity-plugin:corp-sso", "1.0.0", checksum, false), files);
            assertEquals("MARKET_SLOT_CONFLICT", conflict.issues().getFirst().code());
            assertEquals("occupied", conflict.issues().getFirst().params().get("reason"));
            assertEquals("example:identity-plugin:corp-sso", conflict.issues().getFirst().params().get("existingMarketId"));

            // Upgrade succeeds cleanly
            String v11Manifest = """
                    {"id":"example:identity-plugin:corp-sso","kind":"identity-plugin","version":"1.1.0","platformRange":"^5.0.0","sourceLevel":"public","title":"Corp SSO","checksum":"%s"}
                    """.formatted(checksum);
            var upgraded = service.marketSave(new SaveInput(
                    "corp-sso", "example:identity-plugin:corp-sso", "1.1.0", checksum, v11Manifest, true), files);
            assertEquals("1.1.0", upgraded.runtime().diskVersion());

            // Uninstall with mismatched expectedMarketId is rejected with 409 MARKET_SLOT_CONFLICT
            var mismatchDel = assertThrows(PluginFailure.class,
                    () -> service.marketDelete("corp-sso", "other:identity-plugin:corp-sso"));
            assertEquals("MARKET_SLOT_CONFLICT", mismatchDel.code);
            assertEquals("mismatch", mismatchDel.issues.getFirst().params().get("reason"));
            assertTrue(Files.isDirectory(root.resolve("corp-sso")));

            // Uninstall is BLOCKED while enabled in identity-plugins.yaml
            var uninstallBlocked = service.preflightUninstall("corp-sso", "example:identity-plugin:corp-sso");
            assertEquals(2, uninstallBlocked.issues().size());
            assertTrue(uninstallBlocked.issues().stream().anyMatch(i -> i.message().contains("/sso/identity-plugins/corp-sso/callback")));
            assertTrue(uninstallBlocked.issues().stream().anyMatch(i -> i.message().contains("directory synchronization") && i.message().contains("domain-a")));
            assertThrows(PluginFailure.class, () -> service.marketDelete("corp-sso", "example:identity-plugin:corp-sso"));
            assertTrue(Files.isDirectory(root.resolve("corp-sso")));

            // Disable in identity-plugins.yaml -> uninstall succeeds and preserves identity-plugins.yaml
            String disabledYaml = initialYaml.replace("enabled: true", "enabled: false");
            Files.writeString(yamlFile, disabledYaml);
            var uninstallReady = service.preflightUninstall("corp-sso", "example:identity-plugin:corp-sso");
            assertTrue(uninstallReady.issues().isEmpty(), uninstallReady.issues().toString());
            assertEquals("IDENTITY_PLUGIN_REMOVE_DIRECTORY", uninstallReady.impacts().getFirst().code());
            service.marketDelete("corp-sso", "example:identity-plugin:corp-sso");
            assertFalse(Files.exists(root.resolve("corp-sso")));
            assertEquals(disabledYaml, Files.readString(yamlFile));
        }
    }

    @Test
    void refusesOverwritingOrDeletingManualUnmanagedDirectoryWithoutMarketManifest() throws Exception {
        Path root = tempDir.resolve("identity-plugins");
        IdentityPluginTestJar.install(root, "manual-ldap", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);

        try (var registry = new IdentityPluginRegistry(List.of(), root, null, "")) {
            var service = new IdentityPluginMarketService(registry);
            byte[] validJar = buildIdentityJar(IdentityPluginApi.VERSION, "1.0.0", IdentityPluginTestJar.Provider.class);
            Map<String, byte[]> files = Map.of("manual-ldap.jar", validJar);
            String checksum = MarketPluginDirectory.computePayloadChecksum(files);

            var preflight = service.preflight(new PreflightInput(
                    "manual-ldap", "example:identity-plugin:manual-ldap", "1.0.0", checksum, false), files);
            assertEquals("MARKET_SLOT_CONFLICT", preflight.issues().getFirst().code());
            assertEquals("unmanaged", preflight.issues().getFirst().params().get("reason"));

            var saveErr = assertThrows(PluginFailure.class, () -> service.marketSave(new SaveInput(
                    "manual-ldap", "example:identity-plugin:manual-ldap", "1.0.0", checksum,
                    "{\"id\":\"example:identity-plugin:manual-ldap\",\"version\":\"1.0.0\"}", false), files));
            assertEquals("MARKET_SLOT_CONFLICT", saveErr.code);

            var delErr = assertThrows(PluginFailure.class, () -> service.marketDelete("manual-ldap", null));
            assertEquals("MARKET_SLOT_CONFLICT", delErr.code);
            assertEquals("unmanaged", delErr.issues.getFirst().params().get("reason"));
            assertTrue(Files.isDirectory(root.resolve("manual-ldap")));

            // Incomplete ontoplato-market.json (missing platformRange/sourceLevel/checksum) is NOT market-managed,
            // while native plugin loading still works as normal.
            Path partialDir = root.resolve("partial-ldap");
            IdentityPluginTestJar.install(root, "partial-ldap", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
            Files.writeString(partialDir.resolve("ontoplato-market.json"), """
                    {"id":"example:identity-plugin:partial-ldap","version":"1.0.0"}
                    """);
            var partialStatus = registry.runtimeStatus("partial-ldap");
            assertNull(partialStatus.diskMarketId());
            var partialUpgrade = service.preflight(new PreflightInput(
                    "partial-ldap", "example:identity-plugin:partial-ldap", "1.1.0", checksum, true), files);
            assertEquals("MARKET_SLOT_CONFLICT", partialUpgrade.issues().getFirst().code());
            var partialDelete = assertThrows(PluginFailure.class,
                    () -> service.marketDelete("partial-ldap", "example:identity-plugin:partial-ldap"));
            assertEquals("MARKET_SLOT_CONFLICT", partialDelete.code);

            // Garbled platformRange or non-SemVer version in ontoplato-market.json is also rejected from market addressing
            Path garbledDir = root.resolve("garbled-range");
            IdentityPluginTestJar.install(root, "garbled-range", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
            String garbledChecksum = MarketPluginDirectory.computePayloadChecksum(garbledDir);
            Files.writeString(garbledDir.resolve("ontoplato-market.json"), """
                    {"id":"example:identity-plugin:garbled-range","version":"1.0.0","platformRange":"garbled","sourceLevel":"public","checksum":"%s"}
                    """.formatted(garbledChecksum));
            assertNull(registry.runtimeStatus("garbled-range").diskMarketId());
            assertFalse(MarketPluginDirectory.isValidSemverRange("garbled"));
            assertTrue(MarketPluginDirectory.isValidSemverRange(">=5.0.0 <7.0.0"));
            assertTrue(MarketPluginDirectory.isValidSemverRange("^5.0.0 || ~6.1.0"));
            assertFalse(MarketPluginDirectory.isValidSemver("v1.0.0"));
            var garbledDelete = assertThrows(PluginFailure.class,
                    () -> service.marketDelete("garbled-range", "example:identity-plugin:garbled-range"));
            assertEquals("MARKET_SLOT_CONFLICT", garbledDelete.code);
        }
    }

    @Test
    void rejectsMissingClassEntryAndSymlinksWithoutExecutingPluginCodeAndExpandsLiveYamlEnvVars() throws Exception {
        Path root = tempDir.resolve("identity-plugins");
        Path yamlFile = tempDir.resolve("identity-plugins.yaml");
        Files.writeString(yamlFile, "plugins: []\n");

        MockEnvironment env = new MockEnvironment()
                .withProperty("ACTIVE_LDAP_ID", "env-ldap")
                .withProperty("LDAP_ENABLED_FLAG", "true")
                .withProperty("LDAP_CAP", "password")
                .withProperty("SYNC_DOMAIN", "domain-env");

        try (var registry = new IdentityPluginRegistry(List.of(), root, yamlFile, env, "")) {
            var service = new IdentityPluginMarketService(registry);

            // Missing .class entry for declared provider fails static inspection
            byte[] missingClassJar = buildJarWithMissingClass(IdentityPluginApi.VERSION, "com.example.MissingProvider");
            Map<String, byte[]> missingFiles = Map.of("missing.jar", missingClassJar);
            var missingResult = service.preflight(new PreflightInput(
                    "missing-cls", "example:identity-plugin:missing-cls", "1.0.0",
                    MarketPluginDirectory.computePayloadChecksum(missingFiles), false), missingFiles);
            assertEquals("IDENTITY_PLUGIN_INVALID", missingResult.issues().getFirst().code());
            assertTrue(missingResult.issues().getFirst().message().contains("not found in plugin JARs"));

            // Symlinked JAR inside an existing directory is rejected by checksum and inspectLiveDisk
            Path outsideJar = tempDir.resolve("outside-evil.jar");
            Files.write(outsideJar, buildIdentityJar(IdentityPluginApi.VERSION, "1.0.0", IdentityPluginTestJar.Provider.class));
            Path symlinkPluginDir = root.resolve("symlinked-jar");
            Files.createDirectories(symlinkPluginDir);
            Files.createSymbolicLink(symlinkPluginDir.resolve("linked.jar"), outsideJar);
            assertThrows(IOException.class, () -> MarketPluginDirectory.computePayloadChecksum(symlinkPluginDir));
            var disk = MarketPluginDirectory.inspectLiveDisk(symlinkPluginDir, IdentityPluginRegistry.CONTRACT);
            assertFalse(disk.readable());
            assertTrue(disk.problem().contains("Symbolic link"));

            // Env-expanded live YAML blocks uninstall even with unset secret placeholder in settings
            byte[] validJar = buildIdentityJar(IdentityPluginApi.VERSION, "1.0.0", IdentityPluginTestJar.Provider.class);
            Map<String, byte[]> files = Map.of("env-ldap.jar", validJar);
            String checksum = MarketPluginDirectory.computePayloadChecksum(files);
            String envManifest = """
                    {"id":"example:identity-plugin:env-ldap","version":"1.0.0","platformRange":"^5.0.0","sourceLevel":"public","checksum":"%s"}
                    """.formatted(checksum);
            service.marketSave(new SaveInput("env-ldap", "example:identity-plugin:env-ldap", "1.0.0", checksum,
                    envManifest, false), files);
            Files.writeString(yamlFile, """
                    plugins:
                      - id: "${ACTIVE_LDAP_ID}"
                        enabled: "${LDAP_ENABLED_FLAG}"
                        allowedCapabilities: ["${LDAP_CAP}", "directory"]
                        directoryPolicy:
                          cron: "0 0 3 * * *"
                          targetDomainIds: ["${SYNC_DOMAIN}"]
                        settings:
                          bindPassword: "${UNSET_SECRET_MUST_NOT_BREAK_PROJECTION}"
                    """);
            var envBlocked = service.preflightUninstall("env-ldap", "example:identity-plugin:env-ldap");
            assertEquals(2, envBlocked.issues().size());
            assertTrue(envBlocked.issues().stream().anyMatch(i -> i.message().contains("password login")));
            assertTrue(envBlocked.issues().stream().anyMatch(i -> i.message().contains("domain-env")));
            assertThrows(PluginFailure.class, () -> service.marketDelete("env-ldap", "example:identity-plugin:env-ldap"));
        }

        // Startup loader skips symlinked directory and serializes pendingStatus: null explicitly in JSON
        try (var registry = new IdentityPluginRegistry(List.of(), root, null, "")) {
            var runtime = registry.runtimeStatus("symlinked-jar");
            assertEquals("failed", runtime.runtimeStatus());
            assertNull(runtime.pendingStatus());
            assertTrue(runtime.failureReason().contains("Symbolic link"));
            String serialized = new ObjectMapper().writeValueAsString(runtime);
            assertTrue(serialized.contains("\"pendingStatus\":null"), serialized);
        }
    }

    @Test
    void detectsManifestVersionChangeWithIdenticalBytesAndToleratesPostCommitRuntimeReadError() throws Exception {
        Path root = tempDir.resolve("identity-plugins");
        IdentityPluginTestJar.install(root, "same-bytes", IdentityPluginApi.VERSION, IdentityPluginTestJar.Provider.class);
        String checksum = MarketPluginDirectory.computePayloadChecksum(root.resolve("same-bytes"));
        Files.writeString(root.resolve("same-bytes/ontoplato-market.json"), """
                {"id":"example:identity-plugin:same-bytes","version":"1.0.0","platformRange":"^5.0.0","sourceLevel":"public","checksum":"%s"}
                """.formatted(checksum));

        try (var registry = new IdentityPluginRegistry(List.of(), root, null, "")) {
            assertEquals("active", registry.runtimeStatus("same-bytes").pendingStatus());
            Files.writeString(root.resolve("same-bytes/ontoplato-market.json"), """
                    {"id":"example:identity-plugin:same-bytes","version":"1.0.1","platformRange":"^5.0.0","sourceLevel":"public","checksum":"%s"}
                    """.formatted(checksum));
            var changedVersion = registry.runtimeStatus("same-bytes");
            assertEquals("pending_replace", changedVersion.pendingStatus());
            assertEquals("1.0.1", changedVersion.diskVersion());
            assertTrue(changedVersion.restartRequired());
        }

        var mockRegistry = mock(IdentityPluginRegistry.class);
        Path isolatedRoot = tempDir.resolve("post-commit-plugins");
        when(mockRegistry.pluginsRoot()).thenReturn(isolatedRoot);
        when(mockRegistry.readLiveConfiguredSummary(any())).thenReturn(java.util.Optional.empty());
        when(mockRegistry.runtimeStatus("post-commit")).thenThrow(new RuntimeException("transient io glitch"));
        var service = new IdentityPluginMarketService(mockRegistry);
        byte[] validJar = buildIdentityJar(IdentityPluginApi.VERSION, "1.0.0", IdentityPluginTestJar.Provider.class);
        Map<String, byte[]> files = Map.of("post-commit.jar", validJar);
        String filesChecksum = MarketPluginDirectory.computePayloadChecksum(files);
        var saved = service.marketSave(new SaveInput("post-commit", "example:identity-plugin:post-commit", "1.0.0", filesChecksum,
                "{\"id\":\"example:identity-plugin:post-commit\",\"version\":\"1.0.0\"}", false), files);
        assertTrue(saved.restartRequired());
        assertNull(saved.runtime());
        assertTrue(Files.isRegularFile(isolatedRoot.resolve("post-commit/post-commit.jar")));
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

        when(user.getId()).thenReturn(SystemUtils.SUPER_ADMIN);
        when(user.getDomainId()).thenReturn(null);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        mvc.perform(post("/internal/platform/identity-plugins/market/runtime")
                        .header(WorkbenchServiceAuthentication.HEADER, token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.expectedApiVersion").value(IdentityPluginApi.VERSION));

        mvc.perform(post("/internal/platform/identity-plugins/market/runtime")
                        .header(WorkbenchServiceAuthentication.HEADER, token)
                        .header(PreviewExecution.HEADER, "preview"))
                .andExpect(status().isUnprocessableEntity());

        mvc.perform(post("/internal/platform/identity-plugins/market/runtime")
                        .header(WorkbenchServiceAuthentication.HEADER, token)
                        .header(OntologyAgentAccess.AGENT_EXECUTION_HEADER, "1"))
                .andExpect(status().isForbidden());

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

    private static byte[] buildIdentityJarMissingApiHeader(Class<?> provider) throws IOException {
        Manifest manifest = new Manifest();
        manifest.getMainAttributes().put(Attributes.Name.MANIFEST_VERSION, "1.0");
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (var archive = new JarOutputStream(out, manifest)) {
            archive.putNextEntry(new JarEntry(IdentityPluginApi.SERVICE_RESOURCE));
            archive.write(provider.getName().getBytes(StandardCharsets.UTF_8));
            archive.closeEntry();
            addClass(archive, provider);
        }
        return out.toByteArray();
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

    private static byte[] buildJarWithMissingClass(int apiVersion, String fqcn) throws IOException {
        Manifest manifest = new Manifest();
        manifest.getMainAttributes().put(Attributes.Name.MANIFEST_VERSION, "1.0");
        manifest.getMainAttributes().putValue(IdentityPluginApi.MANIFEST_HEADER, Integer.toString(apiVersion));
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (var archive = new JarOutputStream(out, manifest)) {
            archive.putNextEntry(new JarEntry(IdentityPluginApi.SERVICE_RESOURCE));
            archive.write(fqcn.getBytes(StandardCharsets.UTF_8));
            archive.closeEntry();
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
}
