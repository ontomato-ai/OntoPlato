package io.ontomato.dataengine.dataAdapter;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.dao.BusinessConfigDao;
import io.ontomato.dataengine.dao.BusinessConfigDao.AdapterTypeUsage;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginLoader.LoadedPlugin;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginLoader.ProviderDescriptor;
import io.ontomato.dataengine.dataAdapter.DataAdapterPluginLoader.ProviderInspection;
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
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.locks.ReentrantLock;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

/**
 * Deployment-scoped market owner for external Java data adapter plugins.
 *
 * <p>Manages only the plugin subdirectory under {@code adapters/<name>/} (including bundled
 * JDBC drivers and private dependencies) and its deployment {@code market_installation} record;
 * never modifies domain datasources or connection credentials.</p>
 */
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

        ProviderInspection inspection = inspectUploadedFiles(files);
        List<String> providerTypes = inspection.providers().stream().map(ProviderDescriptor::type).toList();
        if (inspection.directory().problem() != null) {
            issues.add(new PluginIssue(
                    inspection.directory().incompatibleApiVersion() ? "DATA_ADAPTER_INCOMPATIBLE_API" : "DATA_ADAPTER_INVALID",
                    inspection.directory().problem(),
                    inspection.directory().jarName() == null ? pluginDir : inspection.directory().jarName(),
                    inspection.directory().incompatibleApiVersion()
                            ? "Build or download a data adapter version targeting OntoPlato-Adapter-Api-Version "
                                    + DataAdapterPluginApi.VERSION + "."
                            : null));
        } else if (inspection.instantiationError() != null) {
            issues.add(new PluginIssue("DATA_ADAPTER_INVALID",
                    "Cannot instantiate DataAdapterProvider: " + inspection.instantiationError(),
                    inspection.directory().jarName() == null ? pluginDir : inspection.directory().jarName(), null));
        } else if (providerTypes.isEmpty()) {
            issues.add(new PluginIssue("DATA_ADAPTER_INVALID",
                    "Data adapter package declared no usable DataAdapterProvider implementations.", pluginDir, null));
        }

        if (issues.isEmpty() && input.provides() != null && !input.provides().isEmpty()) {
            Set<String> declared = new LinkedHashSet<>(input.provides());
            Set<String> actual = new LinkedHashSet<>(providerTypes);
            if (!declared.equals(actual)) {
                issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                        "Declared manifest provides " + declared + " do not match SPI DataAdapterProvider types " + actual + ".",
                        pluginDir, null));
            }
        }

        if (input.replacingInstanceId() != null) {
            Installation prior = installations.get(null, input.replacingInstanceId());
            String priorDir = ownedPluginDir(prior);
            if (!pluginDir.equals(priorDir)) {
                issues.add(new PluginIssue("MARKET_UPGRADE_MISMATCH",
                        "Installation does not own data adapter '" + pluginDir + "'.", pluginDir, null));
            }
        }

        List<Installation> slotOwners = installations.findByProduct(null, PRODUCT_KIND, pluginDir);
        for (Installation owner : slotOwners) {
            if (!owner.facts().id().equals(input.marketId())) {
                issues.add(new PluginIssue("MARKET_SLOT_CONFLICT",
                        "Data adapter directory '" + pluginDir + "' is already managed by market package "
                                + owner.facts().id() + ".",
                        pluginDir, null));
            }
        }

        // Check type collisions against built-in adapters and other external adapter plugins.
        if (!providerTypes.isEmpty()) {
            Map<String, String> claimedByOther = externalTypesClaimedByOtherDirs(pluginDir);
            for (String type : providerTypes) {
                if (registry.builtInTypes().contains(type)) {
                    issues.add(new PluginIssue("DATA_ADAPTER_TYPE_CONFLICT",
                            "Data adapter type '" + type + "' conflicts with a built-in data adapter.",
                            type, null));
                } else if (claimedByOther.containsKey(type)) {
                    issues.add(new PluginIssue("DATA_ADAPTER_TYPE_CONFLICT",
                            "Data adapter type '" + type + "' is already provided by external data adapter '"
                                    + claimedByOther.get(type) + "'.",
                            type, null));
                }
            }
        }

        // Upgrade protection: ensure no adapter type still in use by any datasource is removed by the new version.
        Path targetDir = MarketPluginDirectory.resolvePluginChild(registry.pluginsDir(), pluginDir);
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
                    pluginDir, null));
        }

        impacts.add(new PluginIssue("DATA_ADAPTER_RESTART_REQUIRED",
                "Adapter files will be written to adapters/" + pluginDir
                        + "/. Restart data-engine for the adapter and its JDBC driver to load, "
                        + "then configure connections under Domain Settings -> Data Sources.",
                pluginDir, null));

        return new PreflightResult(
                pluginDir,
                inspection.directory().jarName(),
                inspection.directory().declaredApiVersion(),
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
        try {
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
                throw new UncheckedIOException("Cannot write data adapter directory " + pluginDir, e);
            }

            try {
                Facts facts = buildFacts(artifact, pluginDir, check.providerTypes());
                Installation record = new Installation(artifact.instanceId(), null, facts);
                Installation saved = input.replacing() ? installations.update(record) : installations.create(record);
                swap.commit();
                return new SaveResult(saved, registry.runtimeStatus(pluginDir), check.providerTypes(), true);
            } catch (RuntimeException e) {
                swap.rollback();
                throw e;
            }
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
        if (!types.isEmpty()) {
            for (AdapterTypeUsage usage : businessConfigDao.findAdapterTypeUsages(types)) {
                issues.add(inUseIssue(usage, false));
            }
        }
        List<PluginIssue> impacts = List.of(new PluginIssue(
                "DATA_ADAPTER_REMOVE_DIRECTORY",
                "Directory adapters/" + pluginDir
                        + "/ will be removed. Restart data-engine to unload the adapter.",
                pluginDir, null));
        return new UninstallPreflightResult(pluginDir, List.copyOf(types), List.copyOf(issues), impacts);
    }

    public void marketDelete(UUID instanceId) {
        if (instanceId == null) {
            throw badRequest("instanceId is required.");
        }
        fsLock.lock();
        try {
            UninstallPreflightResult check = preflightUninstall(instanceId);
            if (!check.issues().isEmpty()) {
                throw new Failure(HttpStatus.CONFLICT, "OBJECT_IN_USE",
                        check.issues().getFirst().message(), check.issues());
            }
            DirectorySwap swap;
            try {
                swap = MarketPluginDirectory.stageRemoval(registry.pluginsDir(), check.pluginDir());
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot remove data adapter directory " + check.pluginDir(), e);
            }
            try {
                installations.delete(null, instanceId);
                swap.commit();
            } catch (RuntimeException e) {
                swap.rollback();
                throw e;
            }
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
        Path dir = MarketPluginDirectory.resolvePluginChild(registry.pluginsDir(), assetId);
        if (!Files.isDirectory(dir, LinkOption.NOFOLLOW_LINKS)) {
            throw new PlatformRefusalException(HttpStatus.NOT_FOUND, "DATA_ADAPTER_NOT_FOUND",
                    "Data adapter directory not found: " + assetId);
        }

        AdoptableDirectory asset = describeAdoptable(assetId, dir);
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
        if (!asset.spiCompatible()) {
            DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(dir, DataAdapterPluginLoader.CONTRACT);
            issues.add(new PluginIssue(
                    disk.incompatibleApiVersion() ? "DATA_ADAPTER_INCOMPATIBLE_API" : "DATA_ADAPTER_INVALID",
                    disk.problem() != null ? disk.problem()
                            : "Data adapter directory does not provide a valid DataAdapterProvider SPI implementation.",
                    assetId, null));
        } else if (input.provides() != null && !input.provides().isEmpty()) {
            Set<String> declared = new LinkedHashSet<>(input.provides());
            Set<String> actual = new LinkedHashSet<>(asset.members() == null ? List.of() : asset.members());
            if (!declared.equals(actual)) {
                issues.add(new PluginIssue("MARKET_ADOPT_MISMATCH",
                        "Declared manifest provides " + declared + " do not match live adapter types " + actual + ".",
                        assetId, null));
            }
        }

        if (issues.isEmpty()) {
            impacts.add(new PluginIssue("MARKET_ADOPT_READY",
                    "Matched live data adapter '" + assetId + "' with " + input.marketId() + "@" + input.version()
                            + ". Existing plugin directory and domain datasources will be preserved.",
                    assetId, null));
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
            List<String> types = check.asset().members() == null ? List.of() : check.asset().members();
            Facts facts = buildFacts(artifact, check.asset().assetId(), types);
            return installations.create(new Installation(artifact.instanceId(), null, facts));
        } finally {
            fsLock.unlock();
        }
    }

    private AdoptableDirectory describeAdoptable(String dirName, Path dir) {
        DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(dir, DataAdapterPluginLoader.CONTRACT);
        LoadedPlugin loaded = findLoadedPlugin(dirName);
        List<String> providerTypes;
        boolean spiCompatible;
        String providerLabel = null;
        if (loaded != null && Objects.equals(loaded.checksum(), disk.checksum())) {
            providerTypes = loaded.providerTypes();
            spiCompatible = !providerTypes.isEmpty();
        } else if (disk.problem() == null) {
            ProviderInspection inspection = DataAdapterPluginLoader.inspectProviderDescriptors(
                    dir, DataAdapterRegistry.class.getClassLoader());
            spiCompatible = inspection.valid();
            providerTypes = inspection.providers().stream().map(ProviderDescriptor::type).toList();
            if (!inspection.providers().isEmpty()) {
                providerLabel = inspection.providers().getFirst().label();
            }
        } else {
            providerTypes = List.of();
            spiCompatible = false;
        }
        String label = MarketPluginDirectory.firstNonBlank(disk.title(), providerLabel, dirName);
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

    private Map<String, String> externalTypesClaimedByOtherDirs(String ownDir) {
        Map<String, String> claimed = new LinkedHashMap<>();
        for (LoadedPlugin loaded : registry.loadedPlugins()) {
            if (!ownDir.equals(loaded.pluginDir())) {
                for (String type : loaded.providerTypes()) {
                    claimed.putIfAbsent(type, loaded.pluginDir());
                }
            }
        }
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
        Path liveDir = MarketPluginDirectory.resolvePluginChild(registry.pluginsDir(), pluginDir);
        if (Files.isDirectory(liveDir, LinkOption.NOFOLLOW_LINKS)) {
            ProviderInspection inspection = DataAdapterPluginLoader.inspectProviderDescriptors(
                    liveDir, DataAdapterRegistry.class.getClassLoader());
            for (ProviderDescriptor descriptor : inspection.providers()) {
                types.add(descriptor.type());
            }
        }
        return types;
    }

    private LoadedPlugin findLoadedPlugin(String pluginDir) {
        for (LoadedPlugin loaded : registry.loadedPlugins()) {
            if (pluginDir.equals(loaded.pluginDir())) {
                return loaded;
            }
        }
        return null;
    }

    private static ProviderInspection inspectUploadedFiles(Map<String, byte[]> files) {
        Path temp = null;
        try {
            temp = MarketPluginDirectory.writeTempInspectionDirectory("ontoplato-adapter-preflight-", files);
            return DataAdapterPluginLoader.inspectProviderDescriptors(temp, DataAdapterRegistry.class.getClassLoader());
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot stage data adapter for preflight inspection", e);
        } finally {
            MarketPluginDirectory.deleteRecursivelyQuietly(temp);
        }
    }

    private static PluginIssue inUseIssue(AdapterTypeUsage usage, boolean upgrading) {
        String action = upgrading ? "upgrading to a version that removes" : "uninstalling";
        if ("multi".equals(usage.mode())) {
            String labelSuffix = usage.sourceLabel() != null && !usage.sourceLabel().isBlank()
                    ? " (" + usage.sourceLabel() + ")" : "";
            return new PluginIssue(
                    "DATA_ADAPTER_IN_USE",
                    "Domain '" + usage.domainId() + "' multi-source data source '" + usage.sourceId() + "'"
                            + labelSuffix + " uses adapter type '" + usage.adapterType() + "'.",
                    usage.domainId() + "/multi/" + usage.sourceId(),
                    "Delete, migrate, or reconfigure data source '" + usage.sourceId() + "' in domain '"
                            + usage.domainId() + "' under Domain Settings -> Data Sources before " + action
                            + " adapter type '" + usage.adapterType() + "'.");
        }
        return new PluginIssue(
                "DATA_ADAPTER_IN_USE",
                "Domain '" + usage.domainId() + "' uses adapter type '" + usage.adapterType()
                        + "' as its active data source.",
                usage.domainId() + "/single",
                "Delete, migrate, or reconfigure the data source in domain '" + usage.domainId()
                        + "' under Domain Settings -> Data Sources before " + action
                        + " adapter type '" + usage.adapterType() + "'.");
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
