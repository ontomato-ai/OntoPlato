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
import io.ontomato.dataengine.plugins.ExternalJarLoader;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginFailure;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.service.dataadapter.DataAdapterMarketService.PreflightInput;
import io.ontomato.dataengine.service.dataadapter.DataAdapterMarketService.SaveInput;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.ResultSet;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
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

class DataAdapterMarketServiceTest {
    @TempDir Path tempDir;

    @Test
    void reportsTwoColumnRuntimeStatusWithDiskMetadataWithoutMaskingStartupFailure() throws Exception {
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
                {"id":"example:data-adapter:dm","version":"1.0.0","checksum":"%s","title":"Dameng Adapter","platformRange":"^5.0.0","sourceLevel":"public","provides":["dm"]}
                """.formatted(dmChecksum));

        byte[] badJar = compileAdapterJar(tempDir, "com.example.bad", "BadProvider",
                List.of(new TypeDef("bad", "Bad")), String.valueOf(DataAdapterPluginApi.VERSION + 1), "2.0.0");
        Files.write(badDir.resolve("bad-adapter.jar"), badJar);

        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            Map<String, PluginRuntimeStatus> byId = new LinkedHashMap<>();
            for (var item : registry.runtimeStatuses()) {
                byId.put(item.pluginId(), item);
            }

            var dm = byId.get("dm");
            assertEquals("loaded", dm.runtimeStatus());
            assertEquals("1.0.0", dm.loadedVersion());
            assertEquals(dmChecksum, dm.loadedChecksum());
            assertEquals(List.of("dm"), dm.adapterTypes());
            assertEquals("Dameng Adapter", dm.diskTitle());
            assertEquals("^5.0.0", dm.diskPlatformRange());
            assertEquals("public", dm.diskSourceLevel());
            assertEquals(List.of("dm"), dm.diskProvides());
            assertEquals("active", dm.pendingStatus());
            assertFalse(dm.restartRequired());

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

            // Upgraded on disk with multi-JARs (a-v2 declaring API 2, b-v1 declaring API 1) ->
            // running column keeps v1/API 1 while diskDeclaredApiVersions reports BOTH ["2", "1"] (no early short-circuit)
            Files.deleteIfExists(dmDir.resolve("dm-adapter.jar"));
            Files.write(dmDir.resolve("a-v2.jar"),
                    compileAdapterJar(tempDir, "com.example.dm2", "DmProviderV2",
                            List.of(new TypeDef("dm", "Dameng")), String.valueOf(DataAdapterPluginApi.VERSION + 1), "2.0.0"));
            Files.write(dmDir.resolve("b-v1.jar"),
                    compileAdapterJar(tempDir, "com.example.dm1b", "DmProviderV1B",
                            List.of(new TypeDef("dm-aux", "Dameng Aux")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0"));
            var dmReplaced = registry.runtimeStatus("dm");
            assertEquals("loaded", dmReplaced.runtimeStatus());
            assertEquals("1.0.0", dmReplaced.loadedVersion());
            assertEquals(String.valueOf(DataAdapterPluginApi.VERSION), dmReplaced.declaredApiVersion());
            assertEquals(String.valueOf(DataAdapterPluginApi.VERSION + 1), dmReplaced.diskDeclaredApiVersion());
            assertEquals(
                    List.of(String.valueOf(DataAdapterPluginApi.VERSION + 1), String.valueOf(DataAdapterPluginApi.VERSION)),
                    dmReplaced.diskDeclaredApiVersions());
            assertNull(dmReplaced.diskMissingApiVersionHeader());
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
    void protectsInUseTypesOnUpgradeAndUninstallAndRejectsTypeConflictsAndUnmanagedOverwrite() throws Exception {
        Path pluginsDir = tempDir.resolve("adapters");
        List<AdapterTypeUsage> activeUsages = new ArrayList<>();
        BusinessConfigDao businessConfigDao = mock(BusinessConfigDao.class);
        when(businessConfigDao.findAdapterTypeUsages(anySet())).thenAnswer(inv -> {
            Set<String> types = inv.getArgument(0);
            return activeUsages.stream().filter(u -> types.contains(u.adapterType())).toList();
        });

        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            var service = new DataAdapterMarketService(registry, businessConfigDao);

            // 1. Conflict with built-in "multi" must be rejected
            byte[] conflictJar = compileAdapterJar(tempDir, "com.example.dup", "DupMultiProvider",
                    List.of(new TypeDef("multi", "Shadow Multi")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            Map<String, byte[]> conflictFiles = Map.of("dup.jar", conflictJar);
            var conflictPreflight = service.preflight(new PreflightInput(
                    "shadow", "example:data-adapter:shadow", "1.0.0",
                    MarketPluginDirectory.computePayloadChecksum(conflictFiles), List.of("multi"), false), conflictFiles);
            assertEquals("DATA_ADAPTER_TYPE_CONFLICT", conflictPreflight.issues().getFirst().code());

            // 2. Install v1.0.0 providing ["custom-a", "custom-legacy"]
            byte[] v1Jar = compileAdapterJar(tempDir, "com.example.custom1", "CustomV1",
                    List.of(new TypeDef("custom-a", "Custom A"), new TypeDef("custom-legacy", "Custom Legacy")),
                    String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            byte[] validDriverJar = buildMinimalJar("driver-readme.txt", "jdbc driver payload");
            Map<String, byte[]> v1Files = Map.of("custom-adapter.jar", v1Jar, "jdbc-driver.jar", validDriverJar);
            String v1Checksum = MarketPluginDirectory.computePayloadChecksum(v1Files);
            String v1Manifest = """
                    {"id":"example:data-adapter:custom","version":"1.0.0","platformRange":"^5.0.0","sourceLevel":"public","title":"Custom Adapter","checksum":"%s","provides":["custom-a","custom-legacy"]}
                    """.formatted(v1Checksum);
            var saved = service.marketSave(new SaveInput(
                    "custom", "example:data-adapter:custom", "1.0.0", v1Checksum, v1Manifest,
                    List.of("custom-a", "custom-legacy"), false), v1Files);
            assertTrue(saved.restartRequired());
            assertEquals(List.of("custom-a", "custom-legacy"), saved.providerTypes());
            assertTrue(Files.isRegularFile(pluginsDir.resolve("custom/jdbc-driver.jar")));
            assertTrue(Files.isRegularFile(pluginsDir.resolve("custom/ontoplato-market.json")));

            // Duplicate new install -> MARKET_ALREADY_INSTALLED
            var dupFail = assertThrows(PluginFailure.class, () -> service.marketSave(new SaveInput(
                    "custom", "example:data-adapter:custom", "1.0.0", v1Checksum, v1Manifest,
                    List.of("custom-a", "custom-legacy"), false), v1Files));
            assertEquals("MARKET_ALREADY_INSTALLED", dupFail.code);

            // 3. Another adapter claiming "custom-a" must be rejected as external type conflict
            byte[] otherJar = compileAdapterJar(tempDir, "com.example.other", "OtherCustom",
                    List.of(new TypeDef("custom-a", "Other A")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
            Map<String, byte[]> otherFiles = Map.of("other.jar", otherJar);
            var extConflict = service.preflight(new PreflightInput(
                    "other-custom", "example:data-adapter:other-custom", "1.0.0",
                    MarketPluginDirectory.computePayloadChecksum(otherFiles), List.of("custom-a"), false), otherFiles);
            assertEquals("DATA_ADAPTER_TYPE_CONFLICT", extConflict.issues().getFirst().code());

            // 4. Active datasources use custom-a (with domain display name) and custom-legacy (multi without display name)
            activeUsages.add(new AdapterTypeUsage("domain-sales", "Sales Domain", "single", null, null, "custom-a"));
            activeUsages.add(new AdapterTypeUsage("domain-finance", null, "multi", "erp-legacy", "Legacy ERP", "custom-legacy"));

            // Upgrade to v2.0.0 dropping "custom-legacy" MUST be blocked
            byte[] v2Jar = compileAdapterJar(tempDir, "com.example.custom2", "CustomV2",
                    List.of(new TypeDef("custom-a", "Custom A v2")), String.valueOf(DataAdapterPluginApi.VERSION), "2.0.0");
            Map<String, byte[]> v2Files = Map.of("custom-adapter.jar", v2Jar);
            String v2Checksum = MarketPluginDirectory.computePayloadChecksum(v2Files);
            var upgradeBlocked = service.preflight(new PreflightInput(
                    "custom", "example:data-adapter:custom", "2.0.0", v2Checksum, List.of("custom-a"), true), v2Files);
            assertEquals(1, upgradeBlocked.issues().size());
            assertEquals("DATA_ADAPTER_IN_USE", upgradeBlocked.issues().getFirst().code());
            assertTrue(upgradeBlocked.issues().getFirst().message().contains("domain-finance"));
            assertTrue(upgradeBlocked.issues().getFirst().message().contains("erp-legacy"));
            assertTrue(upgradeBlocked.issues().getFirst().message().contains("custom-legacy"));

            // Uninstall MUST be blocked and enumerate BOTH affected datasources
            var uninstallBlocked = service.preflightUninstall("custom", "example:data-adapter:custom");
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
            // Pre-mark one unrelated type to verify failed delete only rolls back newly-marked types
            registry.markTypesPendingRemoval(List.of("pre-marked-type"));
            assertThrows(PluginFailure.class, () -> service.marketDelete("custom", "example:data-adapter:custom"));
            assertFalse(registry.isPendingRemoval("custom-a"));
            assertFalse(registry.isPendingRemoval("custom-legacy"));
            assertTrue(registry.isPendingRemoval("pre-marked-type"));

            // Uninstall with mismatched expectedMarketId is rejected with 409 MARKET_SLOT_CONFLICT
            var mismatchDel = assertThrows(PluginFailure.class,
                    () -> service.marketDelete("custom", "other:data-adapter:custom"));
            assertEquals("MARKET_SLOT_CONFLICT", mismatchDel.code);
            assertEquals("mismatch", mismatchDel.issues.getFirst().params().get("reason"));

            // Clear usages -> upgrade runs final usage scan ONCE (after pending-removal mark) and succeeds
            activeUsages.clear();
            int[] upgradeScanCount = {0};
            boolean[] markedDuringUpgradeScan = {false};
            when(businessConfigDao.findAdapterTypeUsages(anySet())).thenAnswer(inv -> {
                upgradeScanCount[0]++;
                markedDuringUpgradeScan[0] = registry.isPendingRemoval("custom-legacy");
                Set<String> types = inv.getArgument(0);
                return activeUsages.stream().filter(u -> types.contains(u.adapterType())).toList();
            });
            String v2Manifest = """
                    {"id":"example:data-adapter:custom","version":"2.0.0","platformRange":"^5.0.0","sourceLevel":"public","title":"Custom Adapter","checksum":"%s","provides":["custom-a"]}
                    """.formatted(v2Checksum);
            var upgraded = service.marketSave(new SaveInput(
                    "custom", "example:data-adapter:custom", "2.0.0", v2Checksum, v2Manifest,
                    List.of("custom-a"), true), v2Files);
            assertEquals(1, upgradeScanCount[0], "marketSave must only scan adapter usages once after setting pendingRemoval");
            assertTrue(markedDuringUpgradeScan[0], "dropped type must be marked pending removal BEFORE final usage scan");
            assertEquals(List.of("custom-a"), upgraded.providerTypes());
            assertTrue(registry.isPendingRemoval("custom-legacy"));

            service.marketDelete("custom", "example:data-adapter:custom");
            assertFalse(Files.exists(pluginsDir.resolve("custom")));

            // 5. Refuse overwriting or deleting a manual unmanaged directory without ontoplato-market.json
            Path manualDir = pluginsDir.resolve("manual-db");
            Files.createDirectories(manualDir);
            Files.write(manualDir.resolve("manual.jar"), v2Jar);
            var overwriteBlocked = service.preflight(new PreflightInput(
                    "manual-db", "example:data-adapter:manual-db", "1.0.0", v2Checksum, List.of("custom-a"), false), v2Files);
            assertEquals("MARKET_SLOT_CONFLICT", overwriteBlocked.issues().getFirst().code());
            assertEquals("unmanaged", overwriteBlocked.issues().getFirst().params().get("reason"));
            var delUnmanaged = assertThrows(PluginFailure.class, () -> service.marketDelete("manual-db", null));
            assertEquals("MARKET_SLOT_CONFLICT", delUnmanaged.code);
            assertEquals("unmanaged", delUnmanaged.issues.getFirst().params().get("reason"));
            assertTrue(Files.isDirectory(manualDir));
        }
    }

    @Test
    void businessConfigDaoFindsSingleAndMultiSourceAdapterUsagesAcrossDomains() throws Exception {
        JdbcTemplate jdbc = mock(JdbcTemplate.class);
        doAnswer(inv -> {
            RowCallbackHandler handler = inv.getArgument(1);
            ResultSet rs = mock(ResultSet.class);
            when(rs.getString("id")).thenReturn("domain-a");
            when(rs.getString("domain_name")).thenReturn("Alpha Domain");
            when(rs.getString("content")).thenReturn("{\"dataAdapter\":\"dm\"}");
            handler.processRow(rs);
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
    void neverExecutesPluginCodeDuringPreflightAndEnforcesStartupParityAndPendingRemovalGuard() throws Exception {
        String sentinel = "ontomato.test.adapterSideEffectExecuted";
        System.clearProperty(sentinel);
        Path pluginsDir = tempDir.resolve("adapters");
        BusinessConfigDao businessConfigDao = mock(BusinessConfigDao.class);
        when(businessConfigDao.findAdapterTypeUsages(anySet())).thenReturn(List.of());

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

        // Pre-install "dm" with ontoplato-market.json so startup loads it cleanly
        Path dmDir = pluginsDir.resolve("dm");
        Files.createDirectories(dmDir);
        byte[] dmJar = compileAdapterJar(tempDir, "com.example.dm", "DmLiveProvider",
                List.of(new TypeDef("dm", "Dameng")), String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0");
        Files.write(dmDir.resolve("dm-adapter.jar"), dmJar);
        String dmChecksum = MarketPluginDirectory.computePayloadChecksum(dmDir);
        Files.writeString(dmDir.resolve("ontoplato-market.json"), """
                {"id":"example:data-adapter:dm","version":"1.0.0","platformRange":"^5.0.0","sourceLevel":"public","checksum":"%s","provides":["dm"]}
                """.formatted(dmChecksum));

        try (var registry = new DataAdapterRegistry(new DataRagConfig(), pluginsDir, new JdbcProps())) {
            var service = new DataAdapterMarketService(registry, businessConfigDao);

            // 1. Preflight trap JAR passes WITHOUT executing static initializer or constructor
            Map<String, byte[]> trapFiles = Map.of("trap.jar", trapJar);
            String trapChecksum = MarketPluginDirectory.computePayloadChecksum(trapFiles);
            var preflight = service.preflight(new PreflightInput(
                    "trapdb", "example:data-adapter:trapdb", "1.0.0", trapChecksum, List.of("trapdb"), false), trapFiles);
            assertTrue(preflight.issues().isEmpty(), preflight.issues().toString());
            assertNull(System.getProperty(sentinel), "Preflight must NEVER initialize or instantiate plugin classes");

            // 2. Empty provides or mismatched provides vs OntoPlato-Adapter-Types rejected statically
            var emptyProvides = service.preflight(new PreflightInput(
                    "trapdb", "example:data-adapter:trapdb", "1.0.0", trapChecksum, List.of(), false), trapFiles);
            assertEquals("MARKET_PACKAGE_INVALID", emptyProvides.issues().getFirst().code());

            var mismatchedProvides = service.preflight(new PreflightInput(
                    "trapdb", "example:data-adapter:trapdb", "1.0.0", trapChecksum, List.of("otherdb"), false), trapFiles);
            assertEquals("MARKET_PACKAGE_INVALID", mismatchedProvides.issues().getFirst().code());

            // 3. Unmanaged on-disk directory declaring OntoPlato-Adapter-Types conflicts with preflight
            Path manualDir = pluginsDir.resolve("manual-oracle");
            Files.createDirectories(manualDir);
            byte[] oracleJar = compileCustomProviderJar(tempDir, "com.example.ora2", "OracleManual", """
                    package com.example.ora2;
                    import io.ontomato.dataengine.config.DataRagConfig;
                    import io.ontomato.dataengine.dataAdapter.*;
                    import java.util.List;
                    import java.util.Map;
                    public class OracleManual implements DataAdapterProvider {
                        @Override public String type() { return "oracle"; }
                        @Override public String label() { return "Oracle"; }
                        @Override public boolean requiresJoinFields() { return true; }
                        @Override public List<String> connectionFields() { return List.of("url"); }
                        @Override public Map<String, String> connectionExamples() { return Map.of("url", "jdbc:ora://h/d"); }
                        @Override public DataAdapter create(DataAdapterConnection c, DataRagConfig r, Map<String, Object> rule) { return null; }
                    }
                    """, String.valueOf(DataAdapterPluginApi.VERSION), "1.0.0", "oracle");
            Files.write(manualDir.resolve("oracle.jar"), oracleJar);

            Map<String, byte[]> shadowFiles = Map.of("oracle-shadow.jar", oracleJar);
            var diskConflict = service.preflight(new PreflightInput(
                    "oracle-shadow", "example:data-adapter:oracle-shadow", "1.0.0",
                    MarketPluginDirectory.computePayloadChecksum(shadowFiles), List.of("oracle"), false), shadowFiles);
            assertEquals("DATA_ADAPTER_TYPE_CONFLICT", diskConflict.issues().getFirst().code());
            assertTrue(diskConflict.issues().getFirst().message().contains("manual-oracle"));

            // 4. Pending-removal mark is applied BEFORE the final usage scan and blocks config after delete
            assertTrue(registry.isAvailableForConfiguration("dm"));
            boolean[] markedDuringUsageScan = {false};
            when(businessConfigDao.findAdapterTypeUsages(anySet())).thenAnswer(inv -> {
                markedDuringUsageScan[0] = registry.isPendingRemoval("dm");
                return List.of();
            });
            service.marketDelete("dm", "example:data-adapter:dm");
            assertTrue(markedDuringUsageScan[0], "adapter types must be marked pending removal BEFORE final usage scan");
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

            // 5. Symlinked JAR inside an adapter directory is rejected at startup and checksum time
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

        // 6. Startup loader enforces parity with ontoplato-market.json provides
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
}
