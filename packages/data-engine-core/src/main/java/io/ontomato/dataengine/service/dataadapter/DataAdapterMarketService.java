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
import io.ontomato.dataengine.plugins.MarketPluginDirectory.AdoptableDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.DirectorySwap;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.DiskSnapshot;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginIssue;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Facts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.PackageFacts;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Product;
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
import java.util.UUID;
import java.util.concurrent.locks.ReentrantLock;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

/**
 * Deployment-scoped market owner for external Java data adapter plugins.
 *
 * <p>Manages only the plugin subdirectory under {@code adapters/<name>/} (including bundled
 * JDBC drivers and private dependencies) and its deployment {@code market_installation} record;
 * never modifies domain datasources or connection credentials, and never loads or instantiates
 * untrusted plugin bytecode during preflight, adoption, or in-use checks.</p>
 */
@Slf4j
@Service
public class DataAdapterMarketService {
    public static final String PRODUCT_KIND = "DATA_ADAPTER";
    public static final String TYPE_PRODUCT_KIND = "DATA_ADAPTER_TYPE";
    public static final String MARKET_KIND = "data-adapter";

    private final DataAdapterRegistry registry;
    private final BusinessConfigDao businessConfigDao;
    private final MarketInstallationStore installations;
    private final ReentrantLock fsLock = new ReentrantLock();

    public DataAdapterMarketService(
            DataAdapterRegistry registry,
            BusinessConfigDao businessConfigDao,
            MarketInstallationStore installations) {
        this.registry = registry;
        this.businessConfigDao = businessConfigDao;
        this.installations = installations;
    }

    public static final class Failure extends RuntimeException {
        public final HttpStatus status;
        public final String code;
        public final List<PluginIssue> issues;

        public Failure(HttpStatus status, String code, String message, List<PluginIssue> issues) {
            super(message);
            this.status = status;
            this.code = code;
            this.issues = issues == null ? List.of() : List.copyOf(issues);
        }

        public Map<String, Object> body() {
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("code", code);
            out.put("message", getMessage());
            if (!issues.isEmpty()) {
                out.put("issues", issues);
            }
            return out;
        }
    }

    public record RuntimeReport(
            int expectedApiVersion,
            List<String> builtInTypes,
            List<PluginRuntimeStatus> plugins) {}

    public record PreflightInput(
            String pluginDir,
            String marketId,
            String version,
            String checksum,
            List<String> provides,
            UUID replacingInstanceId) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PreflightResult(
            String pluginDir,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            List<String> providerTypes,
            List<PluginIssue> issues,
            List<PluginIssue> impacts) {}

    public record SaveInput(
            String pluginDir,
            String manifestJson,
            List<String> provides,
            boolean replacing,
            PackageFacts artifact) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record SaveResult(
            Installation installation,
            PluginRuntimeStatus runtime,
            List<String> providerTypes,
            boolean restartRequired) {}

    public record UninstallPreflightResult(
            String pluginDir,
            List<String> providerTypes,
            List<PluginIssue> issues,
            List<PluginIssue> impacts) {}

    public record AdoptPreflightInput(
            String assetId,
            String marketId,
            String version,
            String checksum,
            List<String> provides) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record AdoptPreflightResult(
            AdoptableDirectory asset,
            List<PluginIssue> issues,
            List<PluginIssue> impacts) {}

    public record AdoptInput(
            String assetId,
            String expectedChecksum,
            List<String> provides,
            PackageFacts artifact) {}

    public RuntimeReport runtimeReport() {
        List<String> builtIns = registry.builtInTypes().stream().sorted().toList();
        return new RuntimeReport(DataAdapterPluginApi.VERSION, builtIns, registry.runtimeStatuses());
    }

    public List<AdoptableDirectory> listAdoptable() {
        List<AdoptableDirectory> result = new ArrayList<>();
        for (Path sub : MarketPluginDirectory.listPluginSubdirectories(registry.pluginsDir())) {
            String dirName = sub.getFileName().toString();
            if (!MarketPluginDirectory.isValidDataAdapterDirName(dirName)) {
                continue;
            }
            if (!installations.findByProduct(null, PRODUCT_KIND, dirName).isEmpty()) {
                continue;
            }
            result.add(describeAdoptable(dirName, sub));
        }
        return List.copyOf(result);
    }

    public PreflightResult preflight(PreflightInput input, Map<String, byte[]> files) {
        if (input == null || input.pluginDir() == null || input.marketId() == null || input.checksum() == null) {
            throw badRequest("pluginDir, marketId, and checksum are required.");
        }
        String pluginDir = input.pluginDir().trim();
        List<PluginIssue> issues = new ArrayList<>();
        List<PluginIssue> impacts = new ArrayList<>();

        if (!MarketPluginDirectory.isValidDataAdapterDirName(pluginDir)) {
            issues.add(new PluginIssue("DATA_ADAPTER_ID_INVALID",
                    "Invalid data adapter directory name '" + pluginDir + "'.", pluginDir, null));
            return new PreflightResult(pluginDir, null, null, DataAdapterPluginApi.VERSION, List.of(),
                    List.copyOf(issues), List.of());
        }

        if (files == null || files.isEmpty()) {
            issues.add(new PluginIssue("DATA_ADAPTER_INVALID",
                    "Data adapter package contains no files.", pluginDir, null));
            return new PreflightResult(pluginDir, null, null, DataAdapterPluginApi.VERSION, List.of(),
                    List.copyOf(issues), List.of());
        }
        for (String path : files.keySet()) {
            if (!MarketPluginDirectory.isValidRelativeFilePath(path)) {
                issues.add(new PluginIssue("DATA_ADAPTER_INVALID",
                        "Invalid file path in data adapter package: " + path, path, null));
            }
        }
        if (!issues.isEmpty()) {
            return new PreflightResult(pluginDir, null, null, DataAdapterPluginApi.VERSION, List.of(),
                    List.copyOf(issues), List.of());
        }

        String actualChecksum = MarketPluginDirectory.computePayloadChecksum(files);
        if (!actualChecksum.equals(input.checksum())) {
            issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                    "Data adapter payload checksum does not match manifest checksum.", pluginDir, null));
            return new PreflightResult(pluginDir, null, null, DataAdapterPluginApi.VERSION, List.of(),
                    List.copyOf(issues), List.of());
        }

        DirectoryInspection inspection = inspectUploadedFiles(files);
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
                pluginDir, input.provides(), inspection.declaredAdapterTypes(), inspection.inferredStaticTypes(), issues);

        List<Installation> slotOwners = installations.findByProduct(null, PRODUCT_KIND, pluginDir);
        List<Installation> marketIdOwners = installations.findByMarketId(null, input.marketId());
        if (input.replacingInstanceId() != null) {
            Installation prior = installations.get(null, input.replacingInstanceId());
            String priorDir = ownedPluginDir(prior);
            if (!pluginDir.equals(priorDir) || !input.marketId().equals(prior.facts().id())) {
                issues.add(new PluginIssue("MARKET_UPGRADE_MISMATCH",
                        "Installation does not own data adapter '" + pluginDir + "' for market package "
                                + input.marketId() + ".",
                        pluginDir, null));
            }
            for (Installation owner : slotOwners) {
                if (!owner.instanceId().equals(input.replacingInstanceId())) {
                    issues.add(new PluginIssue("MARKET_SLOT_CONFLICT",
                            "Data adapter directory '" + pluginDir + "' is already managed by installation "
                                    + owner.instanceId() + " (" + owner.facts().id() + ").",
                            pluginDir, null));
                }
            }
            for (Installation owner : marketIdOwners) {
                if (!owner.instanceId().equals(input.replacingInstanceId())) {
                    issues.add(new PluginIssue("MARKET_ALREADY_INSTALLED",
                            "Market package " + input.marketId() + " is already installed under another instance.",
                            input.marketId(), null));
                }
            }
        } else {
            for (Installation owner : slotOwners) {
                if (owner.facts().id().equals(input.marketId())) {
                    issues.add(new PluginIssue("MARKET_ALREADY_INSTALLED",
                            "Data adapter '" + pluginDir + "' (" + input.marketId()
                                    + ") is already installed in deployment scope; use upgrade instead.",
                            pluginDir, null));
                } else {
                    issues.add(new PluginIssue("MARKET_SLOT_CONFLICT",
                            "Data adapter directory '" + pluginDir + "' is already managed by market package "
                                    + owner.facts().id() + ".",
                            pluginDir, null));
                }
            }
            if (slotOwners.isEmpty() && !marketIdOwners.isEmpty()) {
                issues.add(new PluginIssue("MARKET_ALREADY_INSTALLED",
                        "Market package " + input.marketId() + " is already installed in deployment scope.",
                        input.marketId(), null));
            }
        }

        // Check type collisions against built-in adapters, loaded plugins, managed records, and on-disk unmanaged dirs.
        if (!providerTypes.isEmpty()) {
            checkAdapterTypeConflicts(pluginDir, providerTypes, issues);
        }

        Path targetDir;
        try {
            targetDir = MarketPluginDirectory.resolvePluginChild(registry.pluginsDir(), pluginDir);
        } catch (IllegalArgumentException e) {
            issues.add(new PluginIssue("DATA_ADAPTER_INVALID", e.getMessage(), pluginDir, null));
            return new PreflightResult(pluginDir, inspection.jarName(), inspection.declaredApiVersion(),
                    DataAdapterPluginApi.VERSION, providerTypes, List.copyOf(issues), List.copyOf(impacts));
        }

        // Upgrade protection: ensure no adapter type still in use by any datasource is removed by the new version.
        boolean dirExists = Files.exists(targetDir, LinkOption.NOFOLLOW_LINKS);
        if (!providerTypes.isEmpty() && (!slotOwners.isEmpty() || dirExists)) {
            Set<String> existingTypes = resolveExistingTypesForDir(pluginDir, slotOwners);
            Set<String> removedTypes = new LinkedHashSet<>(existingTypes);
            removedTypes.removeAll(providerTypes);
            if (!removedTypes.isEmpty()) {
                for (AdapterTypeUsage usage : businessConfigDao.findAdapterTypeUsages(removedTypes)) {
                    issues.add(inUseIssue(usage, true));
                }
            }
        }

        if (slotOwners.isEmpty() && dirExists) {
            impacts.add(new PluginIssue("MARKET_LOCAL_REPLACE",
                    "Existing unmanaged data adapter directory '" + pluginDir + "' will be replaced. "
                            + "Existing domain datasource configurations and credentials will be preserved.",
                    pluginDir, null, Map.of("kind", MARKET_KIND, "pluginId", pluginDir)));
        }

        impacts.add(new PluginIssue("DATA_ADAPTER_RESTART_REQUIRED",
                "Adapter files will be written to adapters/" + pluginDir
                        + "/. Restart data-engine for the adapter and its JDBC driver to load, "
                        + "then configure connections under Domain Settings -> Data Sources.",
                pluginDir, null, Map.of("pluginDir", pluginDir)));

        return new PreflightResult(
                pluginDir,
                inspection.jarName(),
                inspection.declaredApiVersion(),
                DataAdapterPluginApi.VERSION,
                providerTypes,
                List.copyOf(issues),
                List.copyOf(impacts));
    }

    public SaveResult marketSave(SaveInput input, Map<String, byte[]> files) {
        if (input == null || input.artifact() == null || input.pluginDir() == null) {
            throw badRequest("pluginDir and artifact facts are required.");
        }
        PackageFacts artifact = input.artifact();
        fsLock.lock();
        Set<String> newlyMarkedRemoved = Set.of();
        try {
            String trimmedDir = input.pluginDir().trim();
            List<Installation> priorOwners = MarketPluginDirectory.isValidDataAdapterDirName(trimmedDir)
                    ? installations.findByProduct(null, PRODUCT_KIND, trimmedDir)
                    : List.of();
            if (input.replacing() && input.provides() != null && !input.provides().isEmpty()
                    && MarketPluginDirectory.isValidDataAdapterDirName(trimmedDir)) {
                Set<String> existingTypes = resolveExistingTypesForDir(trimmedDir, priorOwners);
                Set<String> removed = new LinkedHashSet<>(existingTypes);
                input.provides().forEach(item -> {
                    if (item != null) removed.remove(item.trim());
                });
                removed.removeIf(registry::isPendingRemoval);
                if (!removed.isEmpty()) {
                    // Block new datasource writes to types being dropped BEFORE re-checking active usages.
                    registry.markTypesPendingRemoval(removed);
                    newlyMarkedRemoved = removed;
                }
            }

            PreflightResult check = preflight(
                    new PreflightInput(
                            input.pluginDir(),
                            artifact.id(),
                            artifact.version(),
                            artifact.checksum(),
                            input.provides(),
                            input.replacing() ? artifact.instanceId() : null),
                    files);
            if (!check.issues().isEmpty()) {
                registry.unmarkTypesPendingRemoval(newlyMarkedRemoved);
                PluginIssue first = check.issues().getFirst();
                HttpStatus status = isConflictCode(first.code()) ? HttpStatus.CONFLICT : HttpStatus.UNPROCESSABLE_ENTITY;
                throw new Failure(status, first.code(), first.message(), check.issues());
            }

            String pluginDir = check.pluginDir();
            DirectorySwap swap;
            try {
                swap = MarketPluginDirectory.stageAndReplace(
                        registry.pluginsDir(), pluginDir, files, input.manifestJson());
            } catch (IOException e) {
                registry.unmarkTypesPendingRemoval(newlyMarkedRemoved);
                throw new UncheckedIOException("Cannot write data adapter directory " + pluginDir, e);
            }

            Installation saved;
            try {
                Facts facts = buildFacts(artifact, pluginDir, check.providerTypes());
                Installation record = new Installation(artifact.instanceId(), null, facts);
                saved = input.replacing() ? installations.update(record) : installations.create(record);
            } catch (RuntimeException e) {
                registry.unmarkTypesPendingRemoval(newlyMarkedRemoved);
                throw swap.rollback(e);
            }
            // Database write is committed: cleanup, pending-removal update, and runtime read must never fail the response.
            swap.commitQuietly();
            registry.unmarkTypesPendingRemoval(check.providerTypes());
            PluginRuntimeStatus runtime = safeRuntimeStatus(pluginDir);
            return new SaveResult(saved, runtime, check.providerTypes(), true);
        } finally {
            fsLock.unlock();
        }
    }

    public UninstallPreflightResult preflightUninstall(UUID instanceId) {
        if (instanceId == null) {
            throw badRequest("instanceId is required.");
        }
        Installation installation = installations.get(null, instanceId);
        String pluginDir = ownedPluginDir(installation);
        if (pluginDir == null) {
            throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                    "Installation does not own a data adapter.");
        }

        Set<String> types = resolveExistingTypesForDir(pluginDir, List.of(installation));
        List<PluginIssue> issues = new ArrayList<>();
        verifyLiveDirectoryMatchesInstallation(pluginDir, installation, issues);
        if (!types.isEmpty()) {
            for (AdapterTypeUsage usage : businessConfigDao.findAdapterTypeUsages(types)) {
                issues.add(inUseIssue(usage, false));
            }
        }
        List<PluginIssue> impacts = List.of(new PluginIssue(
                "DATA_ADAPTER_REMOVE_DIRECTORY",
                "Directory adapters/" + pluginDir
                        + "/ will be removed. Restart data-engine to unload the adapter.",
                pluginDir, null, Map.of("pluginDir", pluginDir)));
        return new UninstallPreflightResult(pluginDir, List.copyOf(types), List.copyOf(issues), impacts);
    }

    public void marketDelete(UUID instanceId) {
        if (instanceId == null) {
            throw badRequest("instanceId is required.");
        }
        fsLock.lock();
        Set<String> newlyMarkedRemoved = Set.of();
        try {
            Installation installation = installations.get(null, instanceId);
            String pluginDir = ownedPluginDir(installation);
            if (pluginDir != null) {
                Set<String> candidateTypes = new LinkedHashSet<>(resolveExistingTypesForDir(pluginDir, List.of(installation)));
                candidateTypes.removeIf(registry::isPendingRemoval);
                if (!candidateTypes.isEmpty()) {
                    // Block new single/multi-source writes to these types before checking live usages and deleting.
                    registry.markTypesPendingRemoval(candidateTypes);
                    newlyMarkedRemoved = candidateTypes;
                }
            }

            UninstallPreflightResult check = preflightUninstall(instanceId);
            if (!check.issues().isEmpty()) {
                registry.unmarkTypesPendingRemoval(newlyMarkedRemoved);
                String code = check.issues().stream()
                        .anyMatch(issue -> "MARKET_DIRECTORY_MODIFIED".equals(issue.code()))
                        ? "MARKET_DIRECTORY_MODIFIED" : "OBJECT_IN_USE";
                throw new Failure(HttpStatus.CONFLICT, code,
                        check.issues().getFirst().message(), check.issues());
            }
            DirectorySwap swap;
            try {
                swap = MarketPluginDirectory.stageRemoval(registry.pluginsDir(), check.pluginDir());
            } catch (IOException e) {
                registry.unmarkTypesPendingRemoval(newlyMarkedRemoved);
                throw new UncheckedIOException("Cannot remove data adapter directory " + check.pluginDir(), e);
            }
            try {
                installations.delete(null, instanceId);
            } catch (RuntimeException e) {
                registry.unmarkTypesPendingRemoval(newlyMarkedRemoved);
                throw swap.rollback(e);
            }
            // Database deletion is committed: post-commit backup cleanup must never fail the response.
            swap.commitQuietly();
        } finally {
            fsLock.unlock();
        }
    }

    public AdoptPreflightResult preflightAdopt(AdoptPreflightInput input) {
        if (input == null || input.assetId() == null || input.marketId() == null || input.checksum() == null) {
            throw badRequest("assetId, marketId, and checksum are required.");
        }
        String assetId = input.assetId().trim();
        if (!MarketPluginDirectory.isValidDataAdapterDirName(assetId)) {
            throw badRequest("Invalid data adapter directory name: " + assetId);
        }
        Path rawDir = registry.pluginsDir().resolve(assetId);
        if (Files.isSymbolicLink(rawDir)) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "DATA_ADAPTER_INVALID",
                    "Symbolic link is not allowed as a data adapter directory: " + assetId);
        }
        Path dir;
        try {
            dir = MarketPluginDirectory.resolvePluginChild(registry.pluginsDir(), assetId);
        } catch (IllegalArgumentException e) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "DATA_ADAPTER_INVALID", e.getMessage());
        }
        if (!Files.isDirectory(dir, LinkOption.NOFOLLOW_LINKS)) {
            throw new PlatformRefusalException(HttpStatus.NOT_FOUND, "DATA_ADAPTER_NOT_FOUND",
                    "Data adapter directory not found: " + assetId);
        }

        DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(dir, DataAdapterPluginLoader.CONTRACT);
        AdoptableDirectory asset = describeAdoptable(assetId, dir, disk);
        List<PluginIssue> issues = new ArrayList<>();
        List<PluginIssue> impacts = new ArrayList<>();

        if (!installations.findByProduct(null, PRODUCT_KIND, assetId).isEmpty()) {
            issues.add(new PluginIssue("MARKET_ALREADY_MANAGED",
                    "Data adapter '" + assetId + "' is already managed by the market.", assetId, null));
        }
        if (!installations.findByMarketId(null, input.marketId()).isEmpty()) {
            issues.add(new PluginIssue("MARKET_ALREADY_INSTALLED",
                    "Market package " + input.marketId() + " is already installed in deployment scope.",
                    input.marketId(), null));
        }

        String expectedDir = expectedDirFromMarketId(input.marketId());
        if (!assetId.equals(expectedDir)) {
            issues.add(new PluginIssue("MARKET_ADOPT_MISMATCH",
                    "Market package adapter name '" + expectedDir + "' does not match live directory '" + assetId + "'.",
                    assetId, null));
        }
        if (!Objects.equals(asset.digest(), input.checksum())) {
            issues.add(new PluginIssue("MARKET_ADOPT_MISMATCH",
                    "Live data adapter directory payload checksum does not match the selected market artifact.",
                    assetId, null));
        }

        List<String> normalizedProvides = normalizeDeclaredTypes(assetId, input.provides(), issues);
        if (!asset.spiCompatible()) {
            issues.add(new PluginIssue(
                    disk.incompatibleApiVersion() ? "DATA_ADAPTER_INCOMPATIBLE_API" : "DATA_ADAPTER_INVALID",
                    disk.problem() != null ? disk.problem()
                            : "Data adapter directory does not provide a valid DataAdapterProvider SPI implementation.",
                    assetId, null));
        } else if (!normalizedProvides.isEmpty()) {
            List<String> knownLiveTypes = asset.members() == null ? List.of() : asset.members();
            if (!knownLiveTypes.isEmpty()) {
                Set<String> declared = new LinkedHashSet<>(normalizedProvides);
                Set<String> actual = new LinkedHashSet<>(knownLiveTypes);
                if (!declared.equals(actual)) {
                    issues.add(new PluginIssue("MARKET_ADOPT_MISMATCH",
                            "Declared manifest provides " + declared + " do not match live adapter types " + actual + ".",
                            assetId, null));
                }
            }
            // Reuse the shared built-in + external + on-disk type collision check for adoption as well.
            checkAdapterTypeConflicts(assetId, normalizedProvides, issues);
        }

        if (issues.isEmpty()) {
            impacts.add(new PluginIssue("MARKET_ADOPT_READY",
                    "Matched live data adapter '" + assetId + "' with " + input.marketId() + "@" + input.version()
                            + ". Existing plugin directory and domain datasources will be preserved.",
                    assetId, null,
                    Map.of("kind", MARKET_KIND, "assetId", assetId, "marketId", input.marketId(), "version", input.version())));
        }
        return new AdoptPreflightResult(asset, List.copyOf(issues), List.copyOf(impacts));
    }

    public Installation marketAdopt(AdoptInput input) {
        if (input == null || input.artifact() == null || input.assetId() == null || input.expectedChecksum() == null) {
            throw badRequest("assetId, expectedChecksum, and artifact facts are required.");
        }
        PackageFacts artifact = input.artifact();
        fsLock.lock();
        try {
            AdoptPreflightResult check = preflightAdopt(new AdoptPreflightInput(
                    input.assetId(), artifact.id(), artifact.version(), artifact.checksum(), input.provides()));
            if (!Objects.equals(check.asset().digest(), input.expectedChecksum())) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "REVISION_CONFLICT",
                        "Data adapter directory changed before adoption completed: " + input.assetId());
            }
            if (!check.issues().isEmpty()) {
                PluginIssue first = check.issues().getFirst();
                throw new Failure(HttpStatus.CONFLICT, first.code(), first.message(), check.issues());
            }
            List<String> types = (check.asset().members() != null && !check.asset().members().isEmpty())
                    ? check.asset().members()
                    : normalizeDeclaredTypes(check.asset().assetId(), input.provides(), new ArrayList<>());
            Facts facts = buildFacts(artifact, check.asset().assetId(), types);
            return installations.create(new Installation(artifact.instanceId(), null, facts));
        } finally {
            fsLock.unlock();
        }
    }

    private void verifyLiveDirectoryMatchesInstallation(
            String pluginDir,
            Installation installation,
            List<PluginIssue> issues) {
        Path rawDir = registry.pluginsDir().resolve(pluginDir);
        if (Files.isSymbolicLink(rawDir)) {
            issues.add(new PluginIssue(
                    "MARKET_DIRECTORY_MODIFIED",
                    "Live data adapter path '" + pluginDir + "' is a symbolic link and does not match the recorded market installation.",
                    pluginDir,
                    "Inspect adapters/" + pluginDir + " on disk and reconcile the stale market association before uninstalling.",
                    Map.of("kind", MARKET_KIND, "pluginId", pluginDir, "reason", "symlink")));
            return;
        }
        DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(rawDir, DataAdapterPluginLoader.CONTRACT);
        if (!disk.readable()) {
            issues.add(new PluginIssue(
                    "MARKET_DIRECTORY_MODIFIED",
                    "Cannot verify live data adapter directory '" + pluginDir + "' against the recorded market installation: "
                            + disk.problem(),
                    pluginDir,
                    "Inspect permissions and contents of adapters/" + pluginDir + " before uninstalling.",
                    Map.of("kind", MARKET_KIND, "pluginId", pluginDir, "reason", "unreadable")));
            return;
        }
        if (!disk.exists()) {
            return;
        }
        if (!Objects.equals(disk.checksum(), installation.facts().checksum())
                || (disk.marketId() != null && !disk.marketId().equals(installation.facts().id()))) {
            issues.add(new PluginIssue(
                    "MARKET_DIRECTORY_MODIFIED",
                    "Live data adapter directory '" + pluginDir + "' was modified or replaced outside the market "
                            + "(does not match recorded installation " + installation.facts().id() + "@"
                            + installation.facts().version() + "); refusing to delete it blindly.",
                    pluginDir,
                    "Inspect adapters/" + pluginDir + " on disk and reconcile or replace the stale market association before uninstalling.",
                    Map.of("kind", MARKET_KIND, "pluginId", pluginDir, "reason", "modified",
                            "marketId", installation.facts().id(), "version", installation.facts().version())));
        }
    }

    private PluginRuntimeStatus safeRuntimeStatus(String pluginDir) {
        try {
            return registry.runtimeStatus(pluginDir);
        } catch (RuntimeException e) {
            log.warn("Committed data adapter '{}' but failed to read live runtime status: {}",
                    pluginDir, e.getMessage(), e);
            return null;
        }
    }

    private AdoptableDirectory describeAdoptable(String dirName, Path dir) {
        return describeAdoptable(dirName, dir, MarketPluginDirectory.inspectLiveDisk(dir, DataAdapterPluginLoader.CONTRACT));
    }

    private AdoptableDirectory describeAdoptable(String dirName, Path dir, DiskSnapshot disk) {
        LoadedPlugin loaded = findLoadedPlugin(dirName);
        List<String> providerTypes = resolveStaticTypesOnDisk(dirName, disk, loaded);
        boolean spiCompatible = disk.readable() && disk.problem() == null && !disk.providerClasses().isEmpty();
        String label = MarketPluginDirectory.firstNonBlank(disk.title(), dirName);
        String version = MarketPluginDirectory.firstNonBlank(disk.version(), loaded == null ? null : loaded.version());
        return new AdoptableDirectory(
                dirName,
                label,
                version,
                disk.checksum(),
                providerTypes,
                disk.marketId(),
                disk.jarName(),
                disk.declaredApiVersion(),
                DataAdapterPluginApi.VERSION,
                spiCompatible);
    }

    /**
     * Resolves an on-disk adapter directory's declared types using only startup-loaded facts or static
     * metadata/bytecode declarations, without ever instantiating untrusted plugin code.
     */
    private List<String> resolveStaticTypesOnDisk(String dirName, DiskSnapshot disk, LoadedPlugin loaded) {
        if (loaded != null && disk.readable() && Objects.equals(loaded.checksum(), disk.checksum())
                && !loaded.providerTypes().isEmpty()) {
            return loaded.providerTypes();
        }
        if (disk.readable()) {
            if (!disk.manifestProvides().isEmpty()) {
                return disk.manifestProvides();
            }
            if (!disk.declaredAdapterTypes().isEmpty()) {
                return disk.declaredAdapterTypes();
            }
            if (!disk.inferredStaticTypes().isEmpty()) {
                return disk.inferredStaticTypes();
            }
        }
        return List.of();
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
        // 1. Loaded plugins whose directory still exists on disk.
        for (LoadedPlugin loaded : registry.loadedPlugins()) {
            if (!ownDir.equals(loaded.pluginDir())) {
                Path otherDir = registry.pluginsDir().resolve(loaded.pluginDir());
                if (Files.exists(otherDir, LinkOption.NOFOLLOW_LINKS)) {
                    for (String type : loaded.providerTypes()) {
                        claimed.putIfAbsent(type, loaded.pluginDir());
                    }
                }
            }
        }
        // 2. Managed deployment market installations.
        for (Installation installation : installations.list(null)) {
            String dir = ownedPluginDir(installation);
            if (dir == null || ownDir.equals(dir)) {
                continue;
            }
            for (Product product : installation.facts().products()) {
                if (TYPE_PRODUCT_KIND.equals(product.kind()) && "installed".equals(product.ownership())) {
                    claimed.putIfAbsent(product.id(), dir);
                }
            }
        }
        // 3. Unloaded / unmanaged directories currently present on disk (e.g. pending_enable or manual drop-ins).
        for (Path sub : MarketPluginDirectory.listPluginSubdirectories(registry.pluginsDir())) {
            String dirName = sub.getFileName().toString();
            if (ownDir.equals(dirName) || !MarketPluginDirectory.isValidDataAdapterDirName(dirName)) {
                continue;
            }
            DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(sub, DataAdapterPluginLoader.CONTRACT);
            for (String type : resolveStaticTypesOnDisk(dirName, disk, findLoadedPlugin(dirName))) {
                claimed.putIfAbsent(type, dirName);
            }
        }
        return claimed;
    }

    private Set<String> resolveExistingTypesForDir(String pluginDir, List<Installation> matchingInstallations) {
        Set<String> types = new LinkedHashSet<>();
        for (Installation installation : matchingInstallations) {
            for (Product product : installation.facts().products()) {
                if (TYPE_PRODUCT_KIND.equals(product.kind()) && "installed".equals(product.ownership())) {
                    types.add(product.id());
                }
            }
        }
        LoadedPlugin loaded = findLoadedPlugin(pluginDir);
        if (loaded != null) {
            types.addAll(loaded.providerTypes());
        }
        Path rawDir = registry.pluginsDir().resolve(pluginDir);
        if (!Files.isSymbolicLink(rawDir) && Files.isDirectory(rawDir, LinkOption.NOFOLLOW_LINKS)) {
            DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(rawDir, DataAdapterPluginLoader.CONTRACT);
            types.addAll(resolveStaticTypesOnDisk(pluginDir, disk, loaded));
        }
        return types;
    }

    private List<String> validateAndResolveDeclaredTypes(
            String pluginDir,
            List<String> manifestProvides,
            List<String> jarHeaderTypes,
            List<String> inferredStaticTypes,
            List<PluginIssue> issues) {
        List<String> declared = normalizeDeclaredTypes(pluginDir, manifestProvides, issues);
        if (!declared.isEmpty() && jarHeaderTypes != null && !jarHeaderTypes.isEmpty()) {
            Set<String> providesSet = new LinkedHashSet<>(declared);
            Set<String> headerSet = new LinkedHashSet<>(jarHeaderTypes);
            if (!providesSet.equals(headerSet)) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Declared manifest provides " + providesSet + " do not match JAR manifest header "
                                + ExternalJarLoader.ADAPTER_TYPES_MANIFEST_HEADER + " " + headerSet + ".",
                        pluginDir, null));
            }
        }
        if (!declared.isEmpty() && inferredStaticTypes != null && !inferredStaticTypes.isEmpty()) {
            Set<String> providesSet = new LinkedHashSet<>(declared);
            Set<String> inferredSet = new LinkedHashSet<>(inferredStaticTypes);
            if (!providesSet.equals(inferredSet)) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Declared manifest provides " + providesSet
                                + " do not match provider static adapter types " + inferredSet + ".",
                        pluginDir, null));
            }
        }
        return declared;
    }

    private static List<String> normalizeDeclaredTypes(
            String pluginDir,
            List<String> rawProvides,
            List<PluginIssue> issues) {
        if (rawProvides == null || rawProvides.isEmpty()) {
            issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                    "Data adapter package must declare at least one adapter type in manifest provides.",
                    pluginDir, null));
            return List.of();
        }
        Set<String> seen = new LinkedHashSet<>();
        for (String item : rawProvides) {
            if (item == null || item.isBlank() || item.chars().anyMatch(Character::isWhitespace)) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Invalid data adapter type in manifest provides: '" + item + "'.", pluginDir, null));
                continue;
            }
            String trimmed = item.trim();
            if ("multi".equals(trimmed)) {
                issues.add(new PluginIssue("DATA_ADAPTER_TYPE_CONFLICT",
                        "Data adapter package cannot provide reserved built-in type 'multi'.", trimmed, null,
                        Map.of("adapterType", trimmed, "conflictKind", "builtin")));
                continue;
            }
            if (!seen.add(trimmed)) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Duplicate data adapter type in manifest provides: '" + trimmed + "'.", trimmed, null));
            }
        }
        return List.copyOf(seen);
    }

    private LoadedPlugin findLoadedPlugin(String pluginDir) {
        for (LoadedPlugin loaded : registry.loadedPlugins()) {
            if (pluginDir.equals(loaded.pluginDir())) {
                return loaded;
            }
        }
        return null;
    }

    private static DirectoryInspection inspectUploadedFiles(Map<String, byte[]> files) {
        Path temp = null;
        try {
            temp = MarketPluginDirectory.writeTempInspectionDirectory("ontoplato-adapter-preflight-", files);
            return ExternalJarLoader.inspectDirectoryReadOnly(temp, DataAdapterPluginLoader.CONTRACT);
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot stage data adapter for preflight inspection", e);
        } finally {
            MarketPluginDirectory.deleteRecursivelyQuietly(temp);
        }
    }

    private static PluginIssue inUseIssue(AdapterTypeUsage usage, boolean upgrading) {
        String action = upgrading ? "upgrading to a version that removes" : "uninstalling";
        String operation = upgrading ? "upgrade" : "uninstall";
        String domainName = usage.domainName() != null && !usage.domainName().isBlank() ? usage.domainName().trim() : null;
        String domainDisplay = domainName != null ? domainName : usage.domainId();
        if ("multi".equals(usage.mode())) {
            String labelSuffix = usage.sourceLabel() != null && !usage.sourceLabel().isBlank()
                    ? " (" + usage.sourceLabel() + ")" : "";
            Map<String, String> params = new LinkedHashMap<>();
            params.put("mode", "multi");
            params.put("domainId", usage.domainId());
            if (domainName != null) {
                params.put("domainName", domainName);
            }
            params.put("sourceId", usage.sourceId());
            if (usage.sourceLabel() != null && !usage.sourceLabel().isBlank()) {
                params.put("sourceLabel", usage.sourceLabel());
            }
            params.put("adapterType", usage.adapterType());
            params.put("operation", operation);
            return new PluginIssue(
                    "DATA_ADAPTER_IN_USE",
                    "Domain '" + domainDisplay + "' multi-source data source '" + usage.sourceId() + "'"
                            + labelSuffix + " uses adapter type '" + usage.adapterType() + "'.",
                    usage.domainId() + "/multi/" + usage.sourceId(),
                    "Delete, migrate, or reconfigure data source '" + usage.sourceId() + "' in domain '"
                            + domainDisplay + "' under Domain Settings -> Data Sources before " + action
                            + " adapter type '" + usage.adapterType() + "'.",
                    Map.copyOf(params));
        }
        Map<String, String> params = new LinkedHashMap<>();
        params.put("mode", "single");
        params.put("domainId", usage.domainId());
        if (domainName != null) {
            params.put("domainName", domainName);
        }
        params.put("adapterType", usage.adapterType());
        params.put("operation", operation);
        return new PluginIssue(
                "DATA_ADAPTER_IN_USE",
                "Domain '" + domainDisplay + "' uses adapter type '" + usage.adapterType()
                        + "' as its active data source.",
                usage.domainId() + "/single",
                "Delete, migrate, or reconfigure the data source in domain '" + domainDisplay
                        + "' under Domain Settings -> Data Sources before " + action
                        + " adapter type '" + usage.adapterType() + "'.",
                Map.copyOf(params));
    }

    private static Facts buildFacts(PackageFacts artifact, String pluginDir, List<String> providerTypes) {
        List<Product> products = new ArrayList<>(providerTypes.size() + 1);
        products.add(new Product(PRODUCT_KIND, pluginDir, artifact.version(), "installed", pluginDir));
        for (String type : providerTypes) {
            products.add(new Product(TYPE_PRODUCT_KIND, type, artifact.version(), "installed", pluginDir));
        }
        return new Facts(
                artifact.id(),
                artifact.title(),
                artifact.version(),
                artifact.platformRange(),
                artifact.checksum(),
                artifact.sourceLevel(),
                artifact.acquisition(),
                artifact.inputs() == null ? Map.of() : artifact.inputs(),
                List.copyOf(products),
                List.of());
    }

    private static String ownedPluginDir(Installation installation) {
        return installation.facts().products().stream()
                .filter(product -> PRODUCT_KIND.equals(product.kind()) && "installed".equals(product.ownership()))
                .map(Product::id)
                .findFirst()
                .orElse(null);
    }

    private static String expectedDirFromMarketId(String marketId) {
        String[] parts = marketId.split(":", -1);
        return parts.length == 3 ? parts[2] : "";
    }

    private static boolean isConflictCode(String code) {
        return code.startsWith("MARKET_") || "DATA_ADAPTER_TYPE_CONFLICT".equals(code) || "DATA_ADAPTER_IN_USE".equals(code);
    }

    private static PlatformRefusalException badRequest(String message) {
        return new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message);
    }
}
