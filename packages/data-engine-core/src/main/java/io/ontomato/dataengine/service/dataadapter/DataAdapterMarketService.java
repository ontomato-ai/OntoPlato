package io.ontomato.dataengine.service.dataadapter;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.dao.BusinessConfigDao;
import io.ontomato.dataengine.dao.BusinessConfigDao.AdapterTypeUsage;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginApi;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginLoader;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginLoader.LoadedPlugin;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.plugins.ExternalJarLoader;
import io.ontomato.dataengine.plugins.ExternalJarLoader.DirectoryInspection;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.DiskSnapshot;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginFailure;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginIssue;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.locks.ReentrantLock;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

/**
 * Deployment-scoped market owner for external Java data adapter plugins.
 * Manages {@code adapters/<name>/} (with {@code ontoplato-market.json} as single source of truth);
 * never modifies domain datasources, credentials, or {@code market_installation} rows.
 */
@Slf4j
@Service
public class DataAdapterMarketService {
    public static final String MARKET_KIND = "data-adapter";

    private final DataAdapterRegistry registry;
    private final BusinessConfigDao businessConfigDao;
    private final ReentrantLock fsLock = new ReentrantLock();

    public DataAdapterMarketService(DataAdapterRegistry registry, BusinessConfigDao businessConfigDao) {
        this.registry = registry;
        this.businessConfigDao = businessConfigDao;
    }

    public record RuntimeReport(int expectedApiVersion, List<String> builtInTypes, List<PluginRuntimeStatus> plugins) {}

    public record PreflightInput(String pluginDir, String marketId, String version, String checksum,
            List<String> provides, boolean replacing) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PreflightResult(String pluginDir, String jarName, String declaredApiVersion, int expectedApiVersion,
            List<String> providerTypes, List<PluginIssue> issues, List<PluginIssue> impacts) {}

    public record SaveInput(String pluginDir, String marketId, String version, String checksum,
            String manifestJson, List<String> provides, boolean replacing) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record SaveResult(PluginRuntimeStatus runtime, List<String> providerTypes, boolean restartRequired) {}

    public record UninstallPreflightResult(String pluginDir, List<String> providerTypes,
            List<PluginIssue> issues, List<PluginIssue> impacts) {}

    public RuntimeReport runtimeReport() {
        return new RuntimeReport(DataAdapterPluginApi.VERSION,
                registry.builtInTypes().stream().sorted().toList(), registry.runtimeStatuses());
    }

    public PreflightResult preflight(PreflightInput input, Map<String, byte[]> files) {
        return runPreflight(input, files, true);
    }

    private PreflightResult runPreflight(PreflightInput input, Map<String, byte[]> files, boolean checkDroppedTypeUsages) {
        if (input == null || input.pluginDir() == null || input.marketId() == null || input.checksum() == null) {
            throw badRequest("pluginDir, marketId, and checksum are required.");
        }
        String pluginDir = input.pluginDir().trim();
        List<PluginIssue> issues = new ArrayList<>();
        if (!MarketPluginDirectory.isValidDataAdapterDirName(pluginDir)) {
            issues.add(new PluginIssue("DATA_ADAPTER_ID_INVALID",
                    "Invalid data adapter directory name '" + pluginDir + "'.", pluginDir, null));
            return emptyPreflight(pluginDir, issues);
        }
        if (!MarketPluginDirectory.validateUploadedFiles(pluginDir, "DATA_ADAPTER_INVALID", input.checksum(), files, issues)) {
            return emptyPreflight(pluginDir, issues);
        }

        DirectoryInspection inspection = MarketPluginDirectory.inspectUploadedFiles(
                "ontoplato-adapter-preflight-", DataAdapterPluginLoader.CONTRACT, files);
        if (inspection.problem() != null) {
            issues.add(new PluginIssue(
                    inspection.incompatibleApiVersion() ? "DATA_ADAPTER_INCOMPATIBLE_API" : "DATA_ADAPTER_INVALID",
                    inspection.problem(),
                    inspection.jarName() == null ? pluginDir : inspection.jarName(),
                    inspection.incompatibleApiVersion()
                            ? "Build or download a data adapter version targeting OntoPlato-Adapter-Api-Version "
                                    + DataAdapterPluginApi.VERSION + "."
                            : null));
        }

        List<String> providerTypes = validateAndResolveDeclaredTypes(
                pluginDir, input.provides(), inspection.declaredAdapterTypes(), issues);

        Path targetDir = MarketPluginDirectory.checkInstallOrUpgradeSlot(
                registry.pluginsDir(), pluginDir, input.marketId(), input.replacing(),
                MARKET_KIND, "DATA_ADAPTER_INVALID", issues);

        if (!providerTypes.isEmpty()) checkAdapterTypeConflicts(pluginDir, providerTypes, issues);

        if (checkDroppedTypeUsages && input.replacing() && targetDir != null && !providerTypes.isEmpty()) {
            Set<String> removedTypes = new LinkedHashSet<>(resolveExistingTypesForDir(pluginDir, null));
            removedTypes.removeAll(providerTypes);
            if (!removedTypes.isEmpty()) {
                for (AdapterTypeUsage usage : businessConfigDao.findAdapterTypeUsages(removedTypes)) {
                    issues.add(inUseIssue(usage, true));
                }
            }
        }

        List<PluginIssue> impacts = List.of(new PluginIssue("DATA_ADAPTER_RESTART_REQUIRED",
                "Adapter files will be written to adapters/" + pluginDir
                        + "/. Restart data-engine for the adapter and its JDBC driver to load, "
                        + "then configure connections under Domain Settings -> Data Sources.",
                pluginDir, null, Map.of("pluginDir", pluginDir)));
        return new PreflightResult(pluginDir, inspection.jarName(), inspection.declaredApiVersion(),
                DataAdapterPluginApi.VERSION, providerTypes, List.copyOf(issues), impacts);
    }

    public SaveResult marketSave(SaveInput input, Map<String, byte[]> files) {
        if (input == null || input.pluginDir() == null || input.marketId() == null
                || input.checksum() == null || input.manifestJson() == null || input.manifestJson().isBlank()) {
            throw badRequest("pluginDir, marketId, checksum, and manifestJson are required.");
        }
        fsLock.lock();
        try {
            PreflightResult check = runPreflight(new PreflightInput(input.pluginDir(), input.marketId(),
                    input.version(), input.checksum(), input.provides(), input.replacing()), files, false);
            if (!check.issues().isEmpty()) {
                PluginIssue first = check.issues().getFirst();
                HttpStatus status = isConflictCode(first.code()) ? HttpStatus.CONFLICT : HttpStatus.UNPROCESSABLE_ENTITY;
                throw new PluginFailure(status, first.code(), first.message(), check.issues());
            }
            String pluginDir = check.pluginDir();
            Set<String> droppedTypes = Set.of();
            if (input.replacing()) {
                Set<String> existing = new LinkedHashSet<>(resolveExistingTypesForDir(pluginDir, null));
                existing.removeAll(check.providerTypes());
                droppedTypes = existing;
            }
            // Mark newly dropped types pending removal BEFORE the final usage scan to close the concurrent save window.
            List<String> newlyMarked = droppedTypes.stream().filter(t -> !registry.isPendingRemoval(t)).toList();
            registry.markTypesPendingRemoval(newlyMarked);
            boolean committed = false;
            try {
                if (!droppedTypes.isEmpty()) {
                    List<PluginIssue> usageIssues = businessConfigDao.findAdapterTypeUsages(droppedTypes).stream()
                            .map(usage -> inUseIssue(usage, true))
                            .toList();
                    if (!usageIssues.isEmpty()) {
                        throw new PluginFailure(HttpStatus.CONFLICT, "DATA_ADAPTER_IN_USE",
                                usageIssues.getFirst().message(), usageIssues);
                    }
                }
                try {
                    MarketPluginDirectory.replaceDirectory(registry.pluginsDir(), pluginDir, files, input.manifestJson());
                } catch (IOException e) {
                    throw new UncheckedIOException("Cannot write data adapter directory " + pluginDir, e);
                }
                registry.unmarkTypesPendingRemoval(check.providerTypes());
                committed = true;
                return new SaveResult(safeRuntimeStatus(pluginDir), check.providerTypes(), true);
            } finally {
                if (!committed) registry.unmarkTypesPendingRemoval(newlyMarked);
            }
        } finally {
            fsLock.unlock();
        }
    }

    public UninstallPreflightResult preflightUninstall(String pluginDir, String expectedMarketId) {
        String trimmed = requireValidPluginDir(pluginDir);
        DiskSnapshot disk = MarketPluginDirectory.requireManagedDirectoryForUninstall(
                registry.pluginsDir(), trimmed, expectedMarketId, DataAdapterPluginLoader.CONTRACT);

        Set<String> types = resolveExistingTypesForDir(trimmed, disk);
        List<PluginIssue> issues = new ArrayList<>();
        if (!types.isEmpty()) {
            for (AdapterTypeUsage usage : businessConfigDao.findAdapterTypeUsages(types)) {
                issues.add(inUseIssue(usage, false));
            }
        }
        List<PluginIssue> impacts = List.of(new PluginIssue("DATA_ADAPTER_REMOVE_DIRECTORY",
                "Directory adapters/" + trimmed + "/ will be removed. Restart data-engine to unload the adapter.",
                trimmed, null, Map.of("pluginDir", trimmed)));
        return new UninstallPreflightResult(trimmed, List.copyOf(types), List.copyOf(issues), impacts);
    }

    public void marketDelete(String pluginDir, String expectedMarketId) {
        String trimmed = requireValidPluginDir(pluginDir);
        fsLock.lock();
        try {
            DiskSnapshot disk = MarketPluginDirectory.requireManagedDirectoryForUninstall(
                    registry.pluginsDir(), trimmed, expectedMarketId, DataAdapterPluginLoader.CONTRACT);
            Set<String> types = resolveExistingTypesForDir(trimmed, disk);
            // Mark newly removed types pending removal BEFORE the final usage scan to close the concurrent save window.
            List<String> newlyMarked = types.stream().filter(t -> !registry.isPendingRemoval(t)).toList();
            registry.markTypesPendingRemoval(newlyMarked);
            boolean committed = false;
            try {
                if (!types.isEmpty()) {
                    List<PluginIssue> issues = businessConfigDao.findAdapterTypeUsages(types).stream()
                            .map(usage -> inUseIssue(usage, false))
                            .toList();
                    if (!issues.isEmpty()) {
                        throw new PluginFailure(HttpStatus.CONFLICT, "OBJECT_IN_USE",
                                issues.getFirst().message(), issues);
                    }
                }
                try {
                    MarketPluginDirectory.removeDirectory(registry.pluginsDir(), trimmed);
                } catch (IOException e) {
                    throw new UncheckedIOException("Cannot remove data adapter directory " + trimmed, e);
                }
                committed = true;
            } finally {
                if (!committed) registry.unmarkTypesPendingRemoval(newlyMarked);
            }
        } finally {
            fsLock.unlock();
        }
    }

    private void checkAdapterTypeConflicts(String ownDir, Collection<String> providerTypes, List<PluginIssue> issues) {
        Map<String, String> claimedByOther = externalTypesClaimedByOtherDirs(ownDir);
        for (String type : providerTypes) {
            if (registry.builtInTypes().contains(type)) {
                issues.add(new PluginIssue("DATA_ADAPTER_TYPE_CONFLICT",
                        "Data adapter type '" + type + "' conflicts with a built-in data adapter.",
                        type, null, Map.of("adapterType", type, "conflictKind", "builtin")));
            } else if (claimedByOther.containsKey(type)) {
                issues.add(new PluginIssue("DATA_ADAPTER_TYPE_CONFLICT",
                        "Data adapter type '" + type + "' is already provided by external data adapter '"
                                + claimedByOther.get(type) + "'.",
                        type, null, Map.of("adapterType", type, "conflictKind", "external", "otherDir", claimedByOther.get(type))));
            }
        }
    }

    private Map<String, String> externalTypesClaimedByOtherDirs(String ownDir) {
        Map<String, String> claimed = new LinkedHashMap<>();
        for (LoadedPlugin loaded : registry.loadedPlugins()) {
            if (!ownDir.equals(loaded.pluginDir())
                    && Files.exists(registry.pluginsDir().resolve(loaded.pluginDir()), LinkOption.NOFOLLOW_LINKS)) {
                for (String type : loaded.providerTypes()) claimed.putIfAbsent(type, loaded.pluginDir());
            }
        }
        for (Path sub : MarketPluginDirectory.listPluginSubdirectories(registry.pluginsDir())) {
            String dirName = sub.getFileName().toString();
            if (ownDir.equals(dirName) || !MarketPluginDirectory.isValidDataAdapterDirName(dirName)) continue;
            DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(sub, DataAdapterPluginLoader.CONTRACT);
            for (String type : resolveStaticTypesOnDisk(disk, findLoadedPlugin(dirName))) {
                claimed.putIfAbsent(type, dirName);
            }
        }
        return claimed;
    }

    private Set<String> resolveExistingTypesForDir(String pluginDir, DiskSnapshot preloadedDisk) {
        Set<String> types = new LinkedHashSet<>();
        LoadedPlugin loaded = findLoadedPlugin(pluginDir);
        if (loaded != null) types.addAll(loaded.providerTypes());
        DiskSnapshot disk = preloadedDisk;
        if (disk == null) {
            Path rawDir = registry.pluginsDir().resolve(pluginDir);
            if (!Files.isSymbolicLink(rawDir) && Files.isDirectory(rawDir, LinkOption.NOFOLLOW_LINKS)) {
                disk = MarketPluginDirectory.inspectLiveDisk(rawDir, DataAdapterPluginLoader.CONTRACT);
            }
        }
        if (disk != null) types.addAll(resolveStaticTypesOnDisk(disk, loaded));
        return types;
    }

    private static List<String> resolveStaticTypesOnDisk(DiskSnapshot disk, LoadedPlugin loaded) {
        if (loaded != null && disk.readable() && Objects.equals(loaded.checksum(), disk.checksum())
                && !loaded.providerTypes().isEmpty()) {
            return loaded.providerTypes();
        }
        if (disk.readable()) {
            if (!disk.manifestProvides().isEmpty()) return disk.manifestProvides();
            if (!disk.declaredAdapterTypes().isEmpty()) return disk.declaredAdapterTypes();
        }
        return List.of();
    }

    private static List<String> validateAndResolveDeclaredTypes(
            String pluginDir, List<String> manifestProvides, List<String> jarHeaderTypes, List<PluginIssue> issues) {
        if (manifestProvides == null || manifestProvides.isEmpty()) {
            issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                    "Data adapter package must declare at least one adapter type in manifest provides.", pluginDir, null));
            return List.of();
        }
        Set<String> seen = new LinkedHashSet<>();
        for (String item : manifestProvides) {
            if (item == null || item.isBlank() || item.chars().anyMatch(Character::isWhitespace)) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Invalid data adapter type in manifest provides: '" + item + "'.", pluginDir, null));
            } else if ("multi".equals(item.trim())) {
                issues.add(new PluginIssue("DATA_ADAPTER_TYPE_CONFLICT",
                        "Data adapter package cannot provide reserved built-in type 'multi'.", "multi", null,
                        Map.of("adapterType", "multi", "conflictKind", "builtin")));
            } else if (!seen.add(item.trim())) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Duplicate data adapter type in manifest provides: '" + item.trim() + "'.", item.trim(), null));
            }
        }
        if (!seen.isEmpty() && jarHeaderTypes != null && !jarHeaderTypes.isEmpty()) {
            Set<String> headerSet = new LinkedHashSet<>(jarHeaderTypes);
            if (!seen.equals(headerSet)) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Declared manifest provides " + seen + " do not match JAR manifest header "
                                + ExternalJarLoader.ADAPTER_TYPES_MANIFEST_HEADER + " " + headerSet + ".", pluginDir, null));
            }
        }
        return List.copyOf(seen);
    }

    private LoadedPlugin findLoadedPlugin(String pluginDir) {
        return registry.loadedPlugins().stream().filter(l -> pluginDir.equals(l.pluginDir())).findFirst().orElse(null);
    }

    private PluginRuntimeStatus safeRuntimeStatus(String pluginDir) {
        try {
            return registry.runtimeStatus(pluginDir);
        } catch (RuntimeException e) {
            log.warn("Committed data adapter '{}' but failed to read live runtime status: {}", pluginDir, e.getMessage(), e);
            return null;
        }
    }

    private static PluginIssue inUseIssue(AdapterTypeUsage usage, boolean upgrading) {
        String action = upgrading ? "upgrading to a version that removes" : "uninstalling";
        String domainName = usage.domainName() != null && !usage.domainName().isBlank() ? usage.domainName().trim() : null;
        String domainDisplay = domainName != null ? domainName : usage.domainId();
        Map<String, String> params = new LinkedHashMap<>();
        params.put("domainId", usage.domainId());
        if (domainName != null) params.put("domainName", domainName);
        params.put("adapterType", usage.adapterType());
        params.put("operation", upgrading ? "upgrade" : "uninstall");
        if ("multi".equals(usage.mode())) {
            String labelSuffix = usage.sourceLabel() != null && !usage.sourceLabel().isBlank()
                    ? " (" + usage.sourceLabel() + ")" : "";
            params.put("mode", "multi");
            params.put("sourceId", usage.sourceId());
            if (usage.sourceLabel() != null && !usage.sourceLabel().isBlank()) params.put("sourceLabel", usage.sourceLabel());
            return new PluginIssue("DATA_ADAPTER_IN_USE",
                    "Domain '" + domainDisplay + "' multi-source data source '" + usage.sourceId() + "'"
                            + labelSuffix + " uses adapter type '" + usage.adapterType() + "'.",
                    usage.domainId() + "/multi/" + usage.sourceId(),
                    "Delete, migrate, or reconfigure data source '" + usage.sourceId() + "' in domain '" + domainDisplay
                            + "' under Domain Settings -> Data Sources before " + action + " adapter type '" + usage.adapterType() + "'.",
                    Map.copyOf(params));
        }
        params.put("mode", "single");
        return new PluginIssue("DATA_ADAPTER_IN_USE",
                "Domain '" + domainDisplay + "' uses adapter type '" + usage.adapterType() + "' as its active data source.",
                usage.domainId() + "/single",
                "Delete, migrate, or reconfigure the data source in domain '" + domainDisplay
                        + "' under Domain Settings -> Data Sources before " + action + " adapter type '" + usage.adapterType() + "'.",
                Map.copyOf(params));
    }

    private static PreflightResult emptyPreflight(String pluginDir, List<PluginIssue> issues) {
        return new PreflightResult(pluginDir, null, null, DataAdapterPluginApi.VERSION, List.of(), List.copyOf(issues), List.of());
    }

    private static String requireValidPluginDir(String pluginDir) {
        if (pluginDir == null || pluginDir.isBlank()) throw badRequest("pluginDir is required.");
        String trimmed = pluginDir.trim();
        if (!MarketPluginDirectory.isValidDataAdapterDirName(trimmed)) {
            throw badRequest("Invalid data adapter directory name: " + trimmed);
        }
        return trimmed;
    }

    private static boolean isConflictCode(String code) {
        return code.startsWith("MARKET_") || "DATA_ADAPTER_TYPE_CONFLICT".equals(code) || "DATA_ADAPTER_IN_USE".equals(code);
    }

    private static PlatformRefusalException badRequest(String message) {
        return new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message);
    }
}
