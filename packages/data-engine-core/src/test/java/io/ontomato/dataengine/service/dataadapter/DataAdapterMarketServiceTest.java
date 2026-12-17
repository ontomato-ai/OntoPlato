package io.ontomato.dataengine.service.dataadapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anySet;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.ClassRoute;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dao.BusinessConfigDao;
import io.ontomato.dataengine.dao.BusinessConfigDao.AdapterTypeUsage;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginApi;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginLoader;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.MultiDataSourceValidator;
import io.ontomato.dataengine.service.dataadapter.DataAdapterMarketService.AdoptInput;
import io.ontomato.dataengine.service.dataadapter.DataAdapterMarketService.AdoptPreflightInput;
import io.ontomato.dataengine.service.dataadapter.DataAdapterMarketService.PreflightInput;
import io.ontomato.dataengine.service.dataadapter.DataAdapterMarketService.SaveInput;
import io.ontomato.dataengine.plugins.ExternalJarLoader;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.PackageFacts;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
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
import javax.tools.JavaCompiler;
import javax.tools.ToolProvider;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.test.util.ReflectionTestUtils;
import java.sql.ResultSet;

class DataAdapterMarketServiceTest {
    @TempDir Path tempDir;

    @Test
    void reportsTwoColumnRuntimeStatusWithoutMaskingStartupFailure() throws Exception {
        Path pluginsDir = tempDir.resolve("adapters");
        Path dmDir = pluginsDir.resolve("dm");
        Path badDir = pluginsDir.resolve("bad-spi");
        Files.createDirectories(dmDir);
        Files.createDirectories(badDir);

        byte[] dmJar = compileAdapterJar(tempDir, "com.example.dm", "DmProvider",
                List.of(new TypeDef("dm", "Dameng")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
        Files.write(dmDir.resolve("dm-adapter.jar"), dmJar);
        String dmChecksum = MarketPluginDirectory.computePayloadChecksum(dmDir);
        Files.writeString(dmDir.resolve("ontoplato-market.json"), """
                {"id":"example:data-adapter:dm","version":"1.0.0","checksum":"%s","title":"Dameng Adapter"}
                """.formatted(dmChecksum));

        byte[] badJar = compileAdapterJar(tempDir, "com.example.bad", "BadProvider",
                List.of(new TypeDef("bad", "Bad")), String.valueOf(DataAdapterPluginApi.VERSION + 1), "2.0.0");
        Files.write(badDir.resolve("bad-adapter.jar"), badJar);

        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            Map<String, PluginRuntimeStatus> byId = new LinkedHashMap<>();
            for (var item : registry.runtimeStatuses()) {
                byId.put(item.pluginId(), item);
            }

            // Loaded adapter unchanged -> loaded + active
            var dm = byId.get("dm");
            assertEquals("loaded", dm.runtimeStatus());
            assertEquals("1.0.0", dm.loadedVersion());
            assertEquals(dmChecksum, dm.loadedChecksum());
            assertEquals(List.of("dm"), dm.adapterTypes());
            assertEquals("active", dm.pendingStatus());
            assertFalse(dm.restartRequired());

            // Failed incompatible SPI at startup -> failed + active (NOT masked as pending_enable/pending_replace)
            var bad = byId.get("bad-spi");
            assertEquals("failed", bad.runtimeStatus());
            assertEquals("INCOMPATIBLE", bad.nativeStatus());
            assertEquals(String.valueOf(DataAdapterPluginApi.VERSION + 1), bad.declaredApiVersion());
            assertEquals(DataAdapterPluginApi.VERSION, bad.expectedApiVersion());
            assertTrue(bad.failureReason().contains("Incompatible adapter API version"));
            assertEquals("active", bad.pendingStatus());
            assertFalse(bad.restartRequired());

            // Newly installed on disk after startup -> not_found + pending_enable
            Path oracleDir = pluginsDir.resolve("oracle");
            Files.createDirectories(oracleDir);
            Files.write(oracleDir.resolve("oracle-adapter.jar"),
                    compileAdapterJar(tempDir, "com.example.ora", "OraProvider",
                            List.of(new TypeDef("oracle", "Oracle")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0"));
            var ora = registry.runtimeStatus("oracle");
            assertEquals("not_found", ora.runtimeStatus());
            assertEquals("pending_enable", ora.pendingStatus());
            assertTrue(ora.restartRequired());

            // Upgraded on disk -> loaded old version + pending_replace
            Files.writeString(dmDir.resolve("driver.jar"), "new-driver");
            var dmReplaced = registry.runtimeStatus("dm");
            assertEquals("loaded", dmReplaced.runtimeStatus());
            assertEquals("1.0.0", dmReplaced.loadedVersion());
            assertEquals("pending_replace", dmReplaced.pendingStatus());
            assertTrue(dmReplaced.restartRequired());

            // Removed from disk -> loaded + pending_remove
            MarketPluginDirectory.deleteRecursivelyQuietly(dmDir);
            var dmRemoved = registry.runtimeStatus("dm");
            assertEquals("loaded", dmRemoved.runtimeStatus());
            assertEquals("pending_remove", dmRemoved.pendingStatus());
            assertFalse(dmRemoved.diskPresent());
            assertTrue(dmRemoved.restartRequired());
        }
    }

    @Test
    void protectsInUseTypesOnUpgradeAndUninstallAndRejectsTypeConflicts() throws Exception {
        Path pluginsDir = tempDir.resolve("adapters");
        var store = inMemoryStore();
        List<AdapterTypeUsage> activeUsages = new ArrayList<>();
        BusinessConfigDao businessConfigDao = mock(BusinessConfigDao.class);
        when(businessConfigDao.findAdapterTypeUsages(anySet())).thenAnswer(inv -> {
            Set<String> types = inv.getArgument(0);
            return activeUsages.stream().filter(u -> types.contains(u.adapterType())).toList();
        });

        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            var service = new DataAdapterMarketService(registry, businessConfigDao, store);

            // 1. Conflict with built-in "multi" must be rejected
            byte[] conflictJar = compileAdapterJar(tempDir, "com.example.dup", "DupMultiProvider",
                    List.of(new TypeDef("multi", "Shadow Multi")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            Map<String, byte[]> conflictFiles = Map.of("dup.jar", conflictJar);
            var conflictPreflight = service.preflight(new PreflightInput(
                    "shadow", "example:data-adapter:shadow", "1.0.0",
                    MarketPluginDirectory.computePayloadChecksum(conflictFiles), List.of("multi"), null), conflictFiles);
            assertEquals("DATA_ADAPTER_TYPE_CONFLICT", conflictPreflight.issues().getFirst().code());

            // 2. Install v1.0.0 providing two types: ["custom-a", "custom-legacy"]
            byte[] v1Jar = compileAdapterJar(tempDir, "com.example.custom1", "CustomV1",
                    List.of(new TypeDef("custom-a", "Custom A"), new TypeDef("custom-legacy", "Custom Legacy")),
                    String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            byte[] validDriverJar = buildMinimalJar("driver-readme.txt", "jdbc driver payload");
            Map<String, byte[]> v1Files = Map.of("custom-adapter.jar", v1Jar, "jdbc-driver.jar", validDriverJar);
            String v1Checksum = MarketPluginDirectory.computePayloadChecksum(v1Files);
            UUID instanceId = UUID.randomUUID();
            var v1Artifact = new PackageFacts(instanceId, "example:data-adapter:custom", "Custom Adapter",
                    "1.0.0", "^5.0.0", v1Checksum, "public", "file", Map.of());
            var saved = service.marketSave(new SaveInput(
                    "custom", "{\"id\":\"example:data-adapter:custom\",\"version\":\"1.0.0\"}",
                    List.of("custom-a", "custom-legacy"), false, v1Artifact), v1Files);
            assertTrue(saved.restartRequired());
            assertEquals(List.of("custom-a", "custom-legacy"), saved.providerTypes());
            assertTrue(Files.isRegularFile(pluginsDir.resolve("custom/jdbc-driver.jar")));
            assertTrue(Files.isRegularFile(pluginsDir.resolve("custom/ontoplato-market.json")));

            // 3. Another adapter claiming "custom-a" must be rejected as external type conflict
            byte[] otherJar = compileAdapterJar(tempDir, "com.example.other", "OtherCustom",
                    List.of(new TypeDef("custom-a", "Other A")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            Map<String, byte[]> otherFiles = Map.of("other.jar", otherJar);
            var extConflict = service.preflight(new PreflightInput(
                    "other-custom", "example:data-adapter:other-custom", "1.0.0",
                    MarketPluginDirectory.computePayloadChecksum(otherFiles), List.of("custom-a"), null), otherFiles);
            assertEquals("DATA_ADAPTER_TYPE_CONFLICT", extConflict.issues().getFirst().code());

            // 4. Active datasources use custom-a (single with domain display name) and custom-legacy (multi without display name)
            activeUsages.add(new AdapterTypeUsage("domain-sales", "Sales Domain", "single", null, null, "custom-a"));
            activeUsages.add(new AdapterTypeUsage("domain-finance", null, "multi", "erp-legacy", "Legacy ERP", "custom-legacy"));

            // Upgrade to v2.0.0 that drops "custom-legacy" MUST be blocked and name the exact multi-source datasource!
            byte[] v2Jar = compileAdapterJar(tempDir, "com.example.custom2", "CustomV2",
                    List.of(new TypeDef("custom-a", "Custom A v2")), String.valueOf(DataAdapterPluginApi.VERSION), "2.0.0");
            Map<String, byte[]> v2Files = Map.of("custom-adapter.jar", v2Jar);
            String v2Checksum = MarketPluginDirectory.computePayloadChecksum(v2Files);
            var upgradeBlocked = service.preflight(new PreflightInput(
                    "custom", "example:data-adapter:custom", "2.0.0", v2Checksum, List.of("custom-a"), instanceId), v2Files);
            assertEquals(1, upgradeBlocked.issues().size());
            assertEquals("DATA_ADAPTER_IN_USE", upgradeBlocked.issues().getFirst().code());
            assertTrue(upgradeBlocked.issues().getFirst().message().contains("domain-finance"));
            assertTrue(upgradeBlocked.issues().getFirst().message().contains("erp-legacy"));
            assertTrue(upgradeBlocked.issues().getFirst().message().contains("custom-legacy"));
            assertEquals("custom", upgradeBlocked.impacts().getFirst().params().get("pluginDir"));

            // Uninstall MUST be blocked and enumerate BOTH affected datasources (preferring domain display name when present)
            var uninstallBlocked = service.preflightUninstall(instanceId);
            assertEquals(2, uninstallBlocked.issues().size());
            assertTrue(uninstallBlocked.issues().stream().anyMatch(i ->
                    i.message().contains("Sales Domain")
                            && i.message().contains("custom-a")
                            && "Sales Domain".equals(i.params().get("domainName"))
                            && "domain-sales".equals(i.params().get("domainId"))));
            assertTrue(uninstallBlocked.issues().stream().anyMatch(i ->
                    i.message().contains("domain-finance")
                            && i.message().contains("erp-legacy")
                            && !i.params().containsKey("domainName")));
            assertEquals("custom", uninstallBlocked.impacts().getFirst().params().get("pluginDir"));
            assertThrows(DataAdapterMarketService.Failure.class, () -> service.marketDelete(instanceId));

            // Clear usages -> upgrade & uninstall now succeed
            activeUsages.clear();
            var v2Artifact = new PackageFacts(instanceId, "example:data-adapter:custom", "Custom Adapter",
                    "2.0.0", "^5.0.0", v2Checksum, "public", "file", Map.of());
            var upgraded = service.marketSave(new SaveInput(
                    "custom", "{\"id\":\"example:data-adapter:custom\",\"version\":\"2.0.0\"}",
                    List.of("custom-a"), true, v2Artifact), v2Files);
            assertEquals(List.of("custom-a"), upgraded.providerTypes());

            service.marketDelete(instanceId);
            assertFalse(Files.exists(pluginsDir.resolve("custom")));
            assertTrue(store.list(null).isEmpty());
        }
    }

    @Test
    void listsAndAdoptsPreexistingDataAdapterDirectoryInPlace() throws Exception {
        Path pluginsDir = tempDir.resolve("adapters");
        Path db2Dir = pluginsDir.resolve("db2");
        Files.createDirectories(db2Dir);
        byte[] db2Jar = compileAdapterJar(tempDir, "com.example.db2", "Db2Provider",
                List.of(new TypeDef("db2", "IBM DB2")), String.valueOf(DataAdapterPluginApi.VERSION), "1.1.0");
        Files.write(db2Dir.resolve("db2-adapter.jar"), db2Jar);
        String checksum = MarketPluginDirectory.computePayloadChecksum(db2Dir);

        var store = inMemoryStore();
        BusinessConfigDao businessConfigDao = mock(BusinessConfigDao.class);
        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            var service = new DataAdapterMarketService(registry, businessConfigDao, store);

            var adoptable = service.listAdoptable();
            assertEquals(1, adoptable.size());
            assertEquals("db2", adoptable.getFirst().assetId());
            assertEquals(checksum, adoptable.getFirst().digest());
            assertEquals(List.of("db2"), adoptable.getFirst().members());
            assertTrue(adoptable.getFirst().spiCompatible());

            // Provides mismatch rejected
            var mismatch = service.preflightAdopt(new AdoptPreflightInput(
                    "db2", "example:data-adapter:db2", "1.1.0", checksum, List.of("oracle")));
            assertEquals("MARKET_ADOPT_MISMATCH", mismatch.issues().getFirst().code());

            // Matching adoption registers deployment installation without touching directory
            UUID instanceId = UUID.randomUUID();
            var artifact = new PackageFacts(instanceId, "example:data-adapter:db2", "DB2 Adapter",
                    "1.1.0", "^5.0.0", checksum, "public", "file", Map.of());
            Installation adopted = service.marketAdopt(new AdoptInput("db2", checksum, List.of("db2"), artifact));
            assertNull(adopted.domainId());
            assertEquals(2, adopted.facts().products().size());
            assertEquals("DATA_ADAPTER", adopted.facts().products().get(0).kind());
            assertEquals("DATA_ADAPTER_TYPE", adopted.facts().products().get(1).kind());
            assertEquals("db2", adopted.facts().products().get(1).id());
            assertFalse(Files.exists(db2Dir.resolve("ontoplato-market.json")));
            assertTrue(service.listAdoptable().isEmpty());
        }
    }

    @Test
    void businessConfigDaoFindsSingleAndMultiSourceAdapterUsagesAcrossDomains() throws Exception {
        JdbcTemplate jdbc = mock(JdbcTemplate.class);
        doAnswer(inv -> {
            RowCallbackHandler handler = inv.getArgument(1);
            ResultSet rs = mock(ResultSet.class);
            // Row 1: single-source domain using "dm"
            when(rs.getString("id")).thenReturn("domain-a");
            when(rs.getString("domain_name")).thenReturn("Alpha Domain");
            when(rs.getString("content")).thenReturn("{\"dataAdapter\":\"dm\"}");
            handler.processRow(rs);
            // Row 2: multi-source domain using "dm" and "postgresql"
            when(rs.getString("id")).thenReturn("domain-b");
            when(rs.getString("domain_name")).thenReturn(null);
            when(rs.getString("content")).thenReturn("""
                    {
                      "dataAdapter": "multi",
                      "multiDataSource": {
                        "dataSources": [
                          {"id": "pg-main", "label": "Main PG", "adapterType": "postgresql"},
                          {"id": "dm-erp", "label": "ERP Dameng", "adapterType": "dm"}
                        ]
                      }
                    }
                    """);
            handler.processRow(rs);
            // Row 3: switched away to postgresql (saved dm connection in dataAdapterConnections must NOT block)
            when(rs.getString("id")).thenReturn("domain-c");
            when(rs.getString("domain_name")).thenReturn("Gamma Domain");
            when(rs.getString("content")).thenReturn("""
                    {"dataAdapter":"postgresql","dataAdapterConnections":{"dm":{"url":"jdbc:dm://x"}}}
                    """);
            handler.processRow(rs);
            return null;
        }).when(jdbc).query(any(String.class), any(RowCallbackHandler.class));

        BusinessConfigDao dao = new BusinessConfigDao();
        ReflectionTestUtils.setField(dao, "jdbcTemplate", jdbc);
        List<AdapterTypeUsage> usages = dao.findAdapterTypeUsages(Set.of("dm"));
        assertEquals(2, usages.size());
        assertEquals(new AdapterTypeUsage("domain-a", "Alpha Domain", "single", null, null, "dm"), usages.get(0));
        assertEquals(new AdapterTypeUsage("domain-b", null, "multi", "dm-erp", "ERP Dameng", "dm"), usages.get(1));
    }

    @Test
    void neverExecutesPluginBytecodeDuringPreflightAdoptOrUninstallAndValidatesStaticDeclarations() throws Exception {
        String sentinel = "ontomato.test.adapterSideEffectExecuted";
        System.clearProperty(sentinel);
        Path pluginsDir = tempDir.resolve("adapters");
        var store = inMemoryStore();
        BusinessConfigDao businessConfigDao = mock(BusinessConfigDao.class);
        when(businessConfigDao.findAdapterTypeUsages(anySet())).thenReturn(List.of());

        // Compile a DataAdapterProvider whose static initializer AND constructor set a sentinel and throw!
        byte[] trapJar = compileCustomProviderJar(tempDir, "com.example.trap", "TrapProvider", """
                package com.example.trap;
                import io.ontomato.dataengine.config.DataRagConfig;
                import io.ontomato.dataengine.dataAdapter.*;
                import java.util.List;
                import java.util.Map;
                public class TrapProvider implements DataAdapterProvider {
                    static { System.setProperty("%s", "STATIC_RAN"); }
                    public TrapProvider() { System.setProperty("%s", "CTOR_RAN"); throw new RuntimeException("boom"); }
                    @Override public String type() { return "trapdb"; }
                    @Override public String label() { return "Trap DB"; }
                    @Override public boolean requiresJoinFields() { return true; }
                    @Override public List<String> connectionFields() { return List.of("url"); }
                    @Override public Map<String, String> connectionExamples() { return Map.of("url", "jdbc:trap://h/d"); }
                    @Override public DataAdapter create(DataAdapterConnection c, DataRagConfig r, Map<String, Object> rule) { return null; }
                }
                """.formatted(sentinel, sentinel), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0", "trapdb");

        // Compile a non-SPI class to verify bytecode interface check rejects it without executing it
        byte[] nonSpiJar = compileCustomProviderJar(tempDir, "com.example.badspi", "NotAnAdapter", """
                package com.example.badspi;
                public class NotAnAdapter {
                    static { System.setProperty("%s", "NON_SPI_RAN"); }
                    public NotAnAdapter() {}
                }
                """.formatted(sentinel), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0", null);

        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            var service = new DataAdapterMarketService(registry, businessConfigDao, store);

            // 1. Preflight trap JAR: passes structural check WITHOUT executing static initializer or constructor!
            Map<String, byte[]> trapFiles = Map.of("trap.jar", trapJar);
            String trapChecksum = MarketPluginDirectory.computePayloadChecksum(trapFiles);
            var preflight = service.preflight(new PreflightInput(
                    "trapdb", "example:data-adapter:trapdb", "1.0.0", trapChecksum, List.of("trapdb"), null), trapFiles);
            assertTrue(preflight.issues().isEmpty(), preflight.issues().toString());
            assertNull(System.getProperty(sentinel), "Preflight must NEVER initialize or instantiate plugin classes");

            // 2. Empty provides or mismatched provides vs OntoPlato-Adapter-Types must be rejected statically
            var emptyProvides = service.preflight(new PreflightInput(
                    "trapdb", "example:data-adapter:trapdb", "1.0.0", trapChecksum, List.of(), null), trapFiles);
            assertEquals("MARKET_PACKAGE_INVALID", emptyProvides.issues().getFirst().code());

            var mismatchedProvides = service.preflight(new PreflightInput(
                    "trapdb", "example:data-adapter:trapdb", "1.0.0", trapChecksum, List.of("otherdb"), null), trapFiles);
            assertEquals("MARKET_PACKAGE_INVALID", mismatchedProvides.issues().getFirst().code());

            // 3. Non-SPI class rejected by ASM bytecode check without execution
            Map<String, byte[]> nonSpiFiles = Map.of("bad.jar", nonSpiJar);
            var nonSpiResult = service.preflight(new PreflightInput(
                    "badspi", "example:data-adapter:badspi", "1.0.0",
                    MarketPluginDirectory.computePayloadChecksum(nonSpiFiles), List.of("badspi"), null), nonSpiFiles);
            assertEquals("DATA_ADAPTER_INVALID", nonSpiResult.issues().getFirst().code());
            assertTrue(nonSpiResult.issues().getFirst().message().contains("does not implement"));
            assertNull(System.getProperty(sentinel));

            // 4. Adoption list + preflightAdopt + preflightUninstall on on-disk trap dir must NEVER execute plugin code
            Path trapDir = pluginsDir.resolve("trapdb");
            Files.createDirectories(trapDir);
            Files.write(trapDir.resolve("trap.jar"), trapJar);
            var adoptable = service.listAdoptable();
            assertEquals(1, adoptable.size());
            assertEquals(List.of("trapdb"), adoptable.getFirst().members());
            assertTrue(adoptable.getFirst().spiCompatible());
            var adoptPre = service.preflightAdopt(new AdoptPreflightInput(
                    "trapdb", "example:data-adapter:trapdb", "1.0.0", trapChecksum, List.of("trapdb")));
            assertTrue(adoptPre.issues().isEmpty(), adoptPre.issues().toString());
            UUID adoptId = UUID.randomUUID();
            service.marketAdopt(new AdoptInput("trapdb", trapChecksum, List.of("trapdb"),
                    new PackageFacts(adoptId, "example:data-adapter:trapdb", "Trap DB", "1.0.0",
                            "^5.0.0", trapChecksum, "public", "file", Map.of())));
            var uninstallPre = service.preflightUninstall(adoptId);
            assertTrue(uninstallPre.issues().isEmpty(), uninstallPre.issues().toString());
            assertNull(System.getProperty(sentinel), "Adopt & uninstall preflight must NEVER execute plugin code");
        }

        // 5. Startup loader enforces parity: a lying ontoplato-market.json provides is rejected at startup!
        Path lyingRoot = tempDir.resolve("lying-adapters");
        Path lyingDir = lyingRoot.resolve("lying");
        Files.createDirectories(lyingDir);
        Files.write(lyingDir.resolve("lying.jar"), compileAdapterJar(tempDir, "com.example.lying", "LyingProvider",
                List.of(new TypeDef("real-db", "Real DB")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0"));
        Files.writeString(lyingDir.resolve("ontoplato-market.json"), """
                {"id":"example:data-adapter:lying","version":"1.0.0","provides":["fake-db"]}
                """);
        try (var loadResult = DataAdapterPluginLoader.load(lyingRoot, Set.of(), DataAdapterRegistry.class.getClassLoader())) {
            assertTrue(loadResult.providers().isEmpty());
            assertEquals(1, loadResult.skipped().size());
            assertTrue(loadResult.skipped().getFirst().reason().contains("do not match runtime DataAdapterProvider types"));
        }
    }

    @Test
    void blocksPendingRemovedTypesBeforeRestartDetectsDiskConflictsAndPreventsDuplicateOrTamperedOps() throws Exception {
        Path pluginsDir = tempDir.resolve("adapters");
        Path dmDir = pluginsDir.resolve("dm");
        Files.createDirectories(dmDir);
        byte[] dmJar = compileAdapterJar(tempDir, "com.example.dm", "DmLiveProvider",
                List.of(new TypeDef("dm", "Dameng")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
        Files.write(dmDir.resolve("dm-adapter.jar"), dmJar);
        String dmChecksum = MarketPluginDirectory.computePayloadChecksum(dmDir);

        var store = inMemoryStore();
        BusinessConfigDao businessConfigDao = mock(BusinessConfigDao.class);
        when(businessConfigDao.findAdapterTypeUsages(anySet())).thenReturn(List.of());

        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            var service = new DataAdapterMarketService(registry, businessConfigDao, store);

            // Adopt loaded "dm"
            UUID dmId = UUID.randomUUID();
            service.marketAdopt(new AdoptInput("dm", dmChecksum, List.of("dm"),
                    new PackageFacts(dmId, "example:data-adapter:dm", "Dameng", "1.0.0",
                            "^5.0.0", dmChecksum, "public", "file", Map.of())));

            // P1-4: Duplicate new install for the same marketId/dir must be rejected
            UUID dupId = UUID.randomUUID();
            var dupFiles = Map.of("dm-adapter.jar", dmJar);
            var dupFail = assertThrows(DataAdapterMarketService.Failure.class, () -> service.marketSave(new SaveInput(
                    "dm", "{\"id\":\"example:data-adapter:dm\",\"version\":\"1.0.0\",\"provides\":[\"dm\"]}",
                    List.of("dm"), false,
                    new PackageFacts(dupId, "example:data-adapter:dm", "Dameng", "1.0.0",
                            "^5.0.0", dmChecksum, "public", "file", Map.of())), dupFiles));
            assertEquals("MARKET_ALREADY_INSTALLED", dupFail.code);

            // P1-6: Unmanaged on-disk directory (not loaded at startup, not in DB) conflicts with BOTH preflight & adopt!
            Path manualDir = pluginsDir.resolve("manual-oracle");
            Files.createDirectories(manualDir);
            byte[] oracleJar = compileAdapterJar(tempDir, "com.example.ora2", "OracleManual",
                    List.of(new TypeDef("oracle", "Oracle")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            Files.write(manualDir.resolve("oracle.jar"), oracleJar);

            byte[] shadowOracleJar = compileAdapterJar(tempDir, "com.example.ora3", "OracleShadow",
                    List.of(new TypeDef("oracle", "Oracle 2")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            Map<String, byte[]> shadowFiles = Map.of("oracle-shadow.jar", shadowOracleJar);
            String shadowChecksum = MarketPluginDirectory.computePayloadChecksum(shadowFiles);
            var diskConflict = service.preflight(new PreflightInput(
                    "oracle-shadow", "example:data-adapter:oracle-shadow", "1.0.0",
                    shadowChecksum, List.of("oracle"), null), shadowFiles);
            assertEquals("DATA_ADAPTER_TYPE_CONFLICT", diskConflict.issues().getFirst().code());
            assertTrue(diskConflict.issues().getFirst().message().contains("manual-oracle"));

            Path shadowDir = pluginsDir.resolve("oracle-shadow");
            Files.createDirectories(shadowDir);
            Files.write(shadowDir.resolve("oracle-shadow.jar"), shadowOracleJar);
            var adoptConflict = service.preflightAdopt(new AdoptPreflightInput(
                    "oracle-shadow", "example:data-adapter:oracle-shadow", "1.0.0", shadowChecksum, List.of("oracle")));
            assertEquals("DATA_ADAPTER_TYPE_CONFLICT", adoptConflict.issues().getFirst().code());

            // P1-4: Tampering with live directory blocks blind uninstall
            Files.writeString(dmDir.resolve("manual-note.txt"), "tampered");
            var tampered = assertThrows(DataAdapterMarketService.Failure.class, () -> service.marketDelete(dmId));
            assertEquals("MARKET_DIRECTORY_MODIFIED", tampered.code);
            assertTrue(Files.exists(dmDir.resolve("manual-note.txt")));
            Files.delete(dmDir.resolve("manual-note.txt"));

            // P1-6: After uninstall succeeds, "dm" is immediately blocked in BOTH single-source and multi-source writers before restart!
            assertTrue(registry.isAvailableForConfiguration("dm"));
            service.marketDelete(dmId);
            assertTrue(registry.isPendingRemoval("dm"));
            assertFalse(registry.isAvailableForConfiguration("dm"));
            assertThrows(IllegalArgumentException.class, () -> registry.requireConfigurableProvider("dm"));

            DataSourceEntry dmEntry = new DataSourceEntry();
            dmEntry.setId("erp-dm");
            dmEntry.setAdapterType("dm");
            MultiDataSourceDefinition multiDef = new MultiDataSourceDefinition();
            multiDef.setDataSources(List.of(dmEntry));
            multiDef.setClasses(List.of(new ClassRoute()));
            multiDef.setRelationships(List.of());
            var multiProblems = MultiDataSourceValidator.problems(multiDef, registry);
            assertTrue(multiProblems.stream().anyMatch(p -> p.detail().contains("scheduled for removal")),
                    multiProblems.toString());

            // P1-2: Symlinked JAR inside an adapter directory is rejected at startup and checksum time
            Path outsideJar = tempDir.resolve("outside-adapter.jar");
            Files.write(outsideJar, oracleJar);
            Path symDir = pluginsDir.resolve("sym-adapter");
            Files.createDirectories(symDir);
            Files.createSymbolicLink(symDir.resolve("linked.jar"), outsideJar);
            assertThrows(IOException.class, () -> MarketPluginDirectory.computePayloadChecksum(symDir));
            try (var loadWithSymlink = DataAdapterPluginLoader.load(pluginsDir, Set.of(), DataAdapterRegistry.class.getClassLoader())) {
                assertTrue(loadWithSymlink.skipped().stream()
                        .anyMatch(s -> "sym-adapter".equals(s.pluginDir()) && s.reason().contains("Symbolic link")));
            }
        }
    }

    private static byte[] compileCustomProviderJar(
            Path workDir,
            String pkg,
            String className,
            String source,
            String apiVersion,
            String implVersion,
            String adapterTypesHeader) throws Exception {
        Path srcDir = workDir.resolve("src-" + className + "-" + UUID.randomUUID());
        Path outDir = workDir.resolve("out-" + className + "-" + UUID.randomUUID());
        Path pkgDir = srcDir.resolve(pkg.replace('.', '/'));
        Files.createDirectories(pkgDir);
        Files.createDirectories(outDir);
        Path javaFile = pkgDir.resolve(className + ".java");
        Files.writeString(javaFile, source, StandardCharsets.UTF_8);

        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        assertEquals(0, compiler.run(null, null, null, "-proc:none", "-cp", System.getProperty("java.class.path"),
                "-d", outDir.toString(), javaFile.toString()));

        Manifest manifest = new Manifest();
        manifest.getMainAttributes().put(Attributes.Name.MANIFEST_VERSION, "1.0");
        if (apiVersion != null) {
            manifest.getMainAttributes().putValue(DataAdapterPluginApi.MANIFEST_HEADER, apiVersion);
        }
        if (implVersion != null) {
            manifest.getMainAttributes().put(Attributes.Name.IMPLEMENTATION_VERSION, implVersion);
        }
        if (adapterTypesHeader != null) {
            manifest.getMainAttributes().putValue(ExternalJarLoader.ADAPTER_TYPES_MANIFEST_HEADER, adapterTypesHeader);
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (JarOutputStream jar = new JarOutputStream(out, manifest)) {
            try (var files = Files.walk(outDir)) {
                for (Path cls : files.filter(Files::isRegularFile).toList()) {
                    String entryName = outDir.relativize(cls).toString().replace('\\', '/');
                    jar.putNextEntry(new JarEntry(entryName));
                    jar.write(Files.readAllBytes(cls));
                    jar.closeEntry();
                }
            }
            jar.putNextEntry(new JarEntry(DataAdapterPluginApi.SERVICE_RESOURCE));
            jar.write((pkg + "." + className + "\n").getBytes(StandardCharsets.UTF_8));
            jar.closeEntry();
        }
        return out.toByteArray();
    }

    private record TypeDef(String type, String label) {}

    private static byte[] buildMinimalJar(String entryName, String content) throws IOException {
        Manifest manifest = new Manifest();
        manifest.getMainAttributes().put(Attributes.Name.MANIFEST_VERSION, "1.0");
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (JarOutputStream jar = new JarOutputStream(out, manifest)) {
            jar.putNextEntry(new JarEntry(entryName));
            jar.write(content.getBytes(StandardCharsets.UTF_8));
            jar.closeEntry();
        }
        return out.toByteArray();
    }

    private static byte[] compileAdapterJar(
            Path workDir,
            String pkg,
            String baseName,
            List<TypeDef> types,
            String apiVersion,
            String implVersion) throws Exception {
        Path srcDir = workDir.resolve("src-" + baseName + "-" + UUID.randomUUID());
        Path outDir = workDir.resolve("out-" + baseName + "-" + UUID.randomUUID());
        Path pkgDir = srcDir.resolve(pkg.replace('.', '/'));
        Files.createDirectories(pkgDir);
        Files.createDirectories(outDir);

        List<String> javaFiles = new ArrayList<>();
        List<String> fqcns = new ArrayList<>();
        int index = 0;
        for (TypeDef def : types) {
            String className = baseName + (index == 0 ? "" : String.valueOf(index));
            index++;
            String source = """
                    package %s;
                    import io.ontomato.dataengine.config.DataRagConfig;
                    import io.ontomato.dataengine.dataAdapter.*;
                    import java.util.List;
                    import java.util.Map;
                    public class %s implements DataAdapterProvider {
                        @Override public String type() { return "%s"; }
                        @Override public String label() { return "%s"; }
                        @Override public boolean requiresJoinFields() { return true; }
                        @Override public List<String> connectionFields() { return List.of("url"); }
                        @Override public Map<String, String> connectionExamples() { return Map.of("url", "jdbc:%s://host/db"); }
                        @Override public DataAdapter create(DataAdapterConnection c, DataRagConfig r, Map<String, Object> rule) { return null; }
                    }
                    """.formatted(pkg, className, def.type(), def.label(), def.type());
            Path javaFile = pkgDir.resolve(className + ".java");
            Files.writeString(javaFile, source, StandardCharsets.UTF_8);
            javaFiles.add(javaFile.toString());
            fqcns.add(pkg + "." + className);
        }

        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        List<String> args = new ArrayList<>(List.of("-proc:none", "-cp", System.getProperty("java.class.path"), "-d", outDir.toString()));
        args.addAll(javaFiles);
        assertEquals(0, compiler.run(null, null, null, args.toArray(String[]::new)));

        Manifest manifest = new Manifest();
        manifest.getMainAttributes().put(Attributes.Name.MANIFEST_VERSION, "1.0");
        if (apiVersion != null) {
            manifest.getMainAttributes().putValue(DataAdapterPluginApi.MANIFEST_HEADER, apiVersion);
        }
        if (implVersion != null) {
            manifest.getMainAttributes().put(Attributes.Name.IMPLEMENTATION_VERSION, implVersion);
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (JarOutputStream jar = new JarOutputStream(out, manifest)) {
            try (var files = Files.walk(outDir)) {
                for (Path cls : files.filter(Files::isRegularFile).toList()) {
                    String entryName = outDir.relativize(cls).toString().replace('\\', '/');
                    jar.putNextEntry(new JarEntry(entryName));
                    jar.write(Files.readAllBytes(cls));
                    jar.closeEntry();
                }
            }
            jar.putNextEntry(new JarEntry(DataAdapterPluginApi.SERVICE_RESOURCE));
            jar.write((String.join("\n", fqcns) + "\n").getBytes(StandardCharsets.UTF_8));
            jar.closeEntry();
        }
        return out.toByteArray();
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
        doAnswer(inv -> {
            db.remove(inv.getArgument(1));
            return null;
        }).when(store).delete(any(), any());
        return store;
    }
}
