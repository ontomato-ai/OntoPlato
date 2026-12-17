package io.ontomato.dataengine.service.identityplugin;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.identity.spi.IdentityPluginApi;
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
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.ConfiguredPluginSummary;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.LoadStatus;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.PluginState;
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
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.locks.ReentrantLock;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

/**
 * Deployment-scoped market owner for external Java identity plugins.
 *
 * <p>Manages only the plugin directory under {@code identity-plugins/<id>/} and its
 * deployment {@code market_installation} record; never writes {@code identity-plugins.yaml}
 * or {@code .env} credentials.</p>
 */
@Slf4j
@Service
public class IdentityPluginMarketService {
    public static final String PRODUCT_KIND = "IDENTITY_PLUGIN";
    public static final String MARKET_KIND = "identity-plugin";

    private final IdentityPluginRegistry registry;
    private final MarketInstallationStore installations;
    private final ReentrantLock fsLock = new ReentrantLock();

    public IdentityPluginMarketService(IdentityPluginRegistry registry, MarketInstallationStore installations) {
        this.registry = registry;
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

    public record RuntimeReport(int expectedApiVersion, List<PluginRuntimeStatus> plugins) {}

    public record PreflightInput(
            String pluginId,
            String marketId,
            String version,
            String checksum,
            UUID replacingInstanceId) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PreflightResult(
            String pluginId,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            List<String> providerClasses,
            boolean configuredInYaml,
            List<String> configuredCapabilities,
            List<PluginIssue> issues,
            List<PluginIssue> impacts) {}

    public record SaveInput(
            String pluginId,
            String manifestJson,
            boolean replacing,
            PackageFacts artifact) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record SaveResult(
            Installation installation,
            PluginRuntimeStatus runtime,
            boolean restartRequired) {}

    public record UninstallPreflightResult(
            String pluginId,
            List<PluginIssue> issues,
            List<PluginIssue> impacts) {}

    public record AdoptPreflightInput(
            String assetId,
            String marketId,
            String version,
            String checksum) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record AdoptPreflightResult(
            AdoptableDirectory asset,
            List<PluginIssue> issues,
            List<PluginIssue> impacts) {}

    public record AdoptInput(
            String assetId,
            String expectedChecksum,
            PackageFacts artifact) {}

    public RuntimeReport runtimeReport() {
        return new RuntimeReport(IdentityPluginApi.VERSION, registry.runtimeStatuses());
    }

    public List<AdoptableDirectory> listAdoptable() {
        List<AdoptableDirectory> result = new ArrayList<>();
        for (Path sub : MarketPluginDirectory.listPluginSubdirectories(registry.pluginsRoot())) {
            String id = sub.getFileName().toString();
            if (!MarketPluginDirectory.isValidIdentityPluginId(id)) {
                continue;
            }
            if (!installations.findByProduct(null, PRODUCT_KIND, id).isEmpty()) {
                continue;
            }
            result.add(describeAdoptable(id, sub));
        }
        return List.copyOf(result);
    }

    public PreflightResult preflight(PreflightInput input, Map<String, byte[]> files) {
        if (input == null || input.pluginId() == null || input.marketId() == null || input.checksum() == null) {
            throw badRequest("pluginId, marketId, and checksum are required.");
        }
        String pluginId = input.pluginId().trim();
        List<PluginIssue> issues = new ArrayList<>();
        List<PluginIssue> impacts = new ArrayList<>();

        if (!MarketPluginDirectory.isValidIdentityPluginId(pluginId)) {
            issues.add(new PluginIssue("IDENTITY_PLUGIN_ID_INVALID",
                    "Invalid identity plugin ID '" + pluginId + "'. Must match " + IdentityPluginConfig.ID_PATTERN + ".",
                    pluginId, null));
            return new PreflightResult(pluginId, null, null, IdentityPluginApi.VERSION, List.of(),
                    false, List.of(), List.copyOf(issues), List.of());
        }

        if (files == null || files.isEmpty()) {
            issues.add(new PluginIssue("IDENTITY_PLUGIN_INVALID",
                    "Identity plugin package contains no files.", pluginId, null));
            return new PreflightResult(pluginId, null, null, IdentityPluginApi.VERSION, List.of(),
                    false, List.of(), List.copyOf(issues), List.of());
        }
        for (String path : files.keySet()) {
            if (!MarketPluginDirectory.isValidRelativeFilePath(path)) {
                issues.add(new PluginIssue("IDENTITY_PLUGIN_INVALID",
                        "Invalid file path in identity plugin package: " + path, path, null));
            }
        }
        if (!issues.isEmpty()) {
            return new PreflightResult(pluginId, null, null, IdentityPluginApi.VERSION, List.of(),
                    false, List.of(), List.copyOf(issues), List.of());
        }

        String actualChecksum = MarketPluginDirectory.computePayloadChecksum(files);
        if (!actualChecksum.equals(input.checksum())) {
            issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                    "Identity plugin payload checksum does not match manifest checksum.", pluginId, null));
            return new PreflightResult(pluginId, null, null, IdentityPluginApi.VERSION, List.of(),
                    false, List.of(), List.copyOf(issues), List.of());
        }

        DirectoryInspection inspection = inspectUploadedFiles(files);
        if (inspection.problem() != null) {
            issues.add(new PluginIssue(
                    inspection.incompatibleApiVersion() ? "IDENTITY_PLUGIN_INCOMPATIBLE_API" : "IDENTITY_PLUGIN_INVALID",
                    inspection.problem(),
                    inspection.jarName() == null ? pluginId : inspection.jarName(),
                    inspection.incompatibleApiVersion()
                            ? "Build or download a plugin version targeting OntoPlato-Identity-Api-Version " + IdentityPluginApi.VERSION + "."
                            : null));
        } else if (inspection.providerClasses().size() != 1) {
            issues.add(new PluginIssue("IDENTITY_PLUGIN_INVALID",
                    "Identity plugin must declare exactly one SPI provider in "
                            + IdentityPluginRegistry.CONTRACT.serviceResource() + ", found "
                            + inspection.providerClasses().size() + ".",
                    inspection.jarName(), null));
        }

        List<Installation> slotOwners = installations.findByProduct(null, PRODUCT_KIND, pluginId);
        List<Installation> marketIdOwners = installations.findByMarketId(null, input.marketId());
        if (input.replacingInstanceId() != null) {
            Installation prior = installations.get(null, input.replacingInstanceId());
            String priorPluginId = ownedPluginId(prior);
            if (!pluginId.equals(priorPluginId) || !input.marketId().equals(prior.facts().id())) {
                issues.add(new PluginIssue("MARKET_UPGRADE_MISMATCH",
                        "Installation does not own identity plugin '" + pluginId + "' for market package "
                                + input.marketId() + ".",
                        pluginId, null));
            }
            for (Installation owner : slotOwners) {
                if (!owner.instanceId().equals(input.replacingInstanceId())) {
                    issues.add(new PluginIssue("MARKET_SLOT_CONFLICT",
                            "Identity plugin directory '" + pluginId + "' is already managed by installation "
                                    + owner.instanceId() + " (" + owner.facts().id() + ").",
                            pluginId, null));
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
                            "Identity plugin '" + pluginId + "' (" + input.marketId()
                                    + ") is already installed in deployment scope; use upgrade instead.",
                            pluginId, null));
                } else {
                    issues.add(new PluginIssue("MARKET_SLOT_CONFLICT",
                            "Identity plugin directory '" + pluginId + "' is already managed by market package "
                                    + owner.facts().id() + ".",
                            pluginId, null));
                }
            }
            if (slotOwners.isEmpty() && !marketIdOwners.isEmpty()) {
                issues.add(new PluginIssue("MARKET_ALREADY_INSTALLED",
                        "Market package " + input.marketId() + " is already installed in deployment scope.",
                        input.marketId(), null));
            }
        }

        Path targetDir;
        try {
            targetDir = MarketPluginDirectory.resolvePluginChild(registry.pluginsRoot(), pluginId);
        } catch (IllegalArgumentException e) {
            issues.add(new PluginIssue("IDENTITY_PLUGIN_INVALID", e.getMessage(), pluginId, null));
            return new PreflightResult(pluginId, inspection.jarName(), inspection.declaredApiVersion(),
                    IdentityPluginApi.VERSION, inspection.providerClasses(), false, List.of(),
                    List.copyOf(issues), List.copyOf(impacts));
        }
        boolean dirExists = Files.exists(targetDir, LinkOption.NOFOLLOW_LINKS);
        if (slotOwners.isEmpty() && dirExists) {
            impacts.add(new PluginIssue("MARKET_LOCAL_REPLACE",
                    "Existing unmanaged identity plugin directory '" + pluginId + "' will be replaced. "
                            + "Existing identity-plugins.yaml configuration will be preserved.",
                    pluginId, null, Map.of("kind", MARKET_KIND, "pluginId", pluginId)));
        }

        Optional<ConfiguredPluginSummary> configured = findEffectiveConfigEntry(pluginId);
        boolean configuredInYaml = configured.isPresent();
        List<String> configuredCapabilities = configured
                .map(entry -> entry.allowedCapabilities().stream().map(Capability::wireName).sorted().toList())
                .orElse(List.of());
        if (configuredInYaml) {
            impacts.add(new PluginIssue("IDENTITY_PLUGIN_CONFIG_PRESERVED",
                    "Existing identity-plugins.yaml entry for '" + pluginId
                            + "' will be preserved. Restart data-engine for the new plugin files to take effect.",
                    pluginId, null, Map.of("pluginId", pluginId)));
        } else {
            impacts.add(new PluginIssue("IDENTITY_PLUGIN_RESTART_REQUIRED",
                    "Plugin files will be written to identity-plugins/" + pluginId
                            + "/. Register the plugin in identity-plugins.yaml and restart data-engine to activate it.",
                    pluginId, null, Map.of("pluginId", pluginId)));
        }

        return new PreflightResult(
                pluginId,
                inspection.jarName(),
                inspection.declaredApiVersion(),
                IdentityPluginApi.VERSION,
                inspection.providerClasses(),
                configuredInYaml,
                configuredCapabilities,
                List.copyOf(issues),
                List.copyOf(impacts));
    }

    public SaveResult marketSave(SaveInput input, Map<String, byte[]> files) {
        if (input == null || input.artifact() == null || input.pluginId() == null) {
            throw badRequest("pluginId and artifact facts are required.");
        }
        PackageFacts artifact = input.artifact();
        fsLock.lock();
        try {
            PreflightResult check = preflight(
                    new PreflightInput(input.pluginId(), artifact.id(), artifact.version(), artifact.checksum(),
                            input.replacing() ? artifact.instanceId() : null),
                    files);
            if (!check.issues().isEmpty()) {
                PluginIssue first = check.issues().getFirst();
                HttpStatus status = first.code().startsWith("MARKET_") ? HttpStatus.CONFLICT : HttpStatus.UNPROCESSABLE_ENTITY;
                throw new Failure(status, first.code(), first.message(), check.issues());
            }

            String pluginId = check.pluginId();
            DirectorySwap swap;
            try {
                swap = MarketPluginDirectory.stageAndReplace(
                        registry.pluginsRoot(), pluginId, files, input.manifestJson());
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot write identity plugin directory " + pluginId, e);
            }

            Installation saved;
            try {
                Facts facts = buildFacts(artifact, pluginId);
                Installation record = new Installation(artifact.instanceId(), null, facts);
                saved = input.replacing() ? installations.update(record) : installations.create(record);
            } catch (RuntimeException e) {
                throw swap.rollback(e);
            }
            // Database write is committed: cleanup and runtime read must never roll back or fail the response.
            swap.commitQuietly();
            PluginRuntimeStatus runtime = safeRuntimeStatus(pluginId);
            return new SaveResult(saved, runtime, true);
        } finally {
            fsLock.unlock();
        }
    }

    public UninstallPreflightResult preflightUninstall(UUID instanceId) {
        if (instanceId == null) {
            throw badRequest("instanceId is required.");
        }
        Installation installation = installations.get(null, instanceId);
        String pluginId = ownedPluginId(installation);
        if (pluginId == null) {
            throw new PlatformRefusalException(HttpStatus.CONFLICT, "MARKET_UPGRADE_MISMATCH",
                    "Installation does not own an identity plugin.");
        }

        List<PluginIssue> issues = new ArrayList<>();
        verifyLiveDirectoryMatchesInstallation(pluginId, installation, issues);
        issues.addAll(findInUseReferences(pluginId));
        List<PluginIssue> impacts = List.of(new PluginIssue(
                "IDENTITY_PLUGIN_REMOVE_DIRECTORY",
                "Directory identity-plugins/" + pluginId
                        + "/ will be removed. identity-plugins.yaml and .env credentials are left untouched; "
                        + "restart data-engine to unload the plugin.",
                pluginId, null, Map.of("pluginId", pluginId)));
        return new UninstallPreflightResult(pluginId, List.copyOf(issues), impacts);
    }

    public void marketDelete(UUID instanceId) {
        if (instanceId == null) {
            throw badRequest("instanceId is required.");
        }
        fsLock.lock();
        try {
            UninstallPreflightResult check = preflightUninstall(instanceId);
            if (!check.issues().isEmpty()) {
                String code = check.issues().stream()
                        .anyMatch(issue -> "MARKET_DIRECTORY_MODIFIED".equals(issue.code()))
                        ? "MARKET_DIRECTORY_MODIFIED" : "OBJECT_IN_USE";
                throw new Failure(HttpStatus.CONFLICT, code,
                        check.issues().getFirst().message(), check.issues());
            }
            DirectorySwap swap;
            try {
                swap = MarketPluginDirectory.stageRemoval(registry.pluginsRoot(), check.pluginId());
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot remove identity plugin directory " + check.pluginId(), e);
            }
            try {
                installations.delete(null, instanceId);
            } catch (RuntimeException e) {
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
        if (!MarketPluginDirectory.isValidIdentityPluginId(assetId)) {
            throw badRequest("Invalid identity plugin ID: " + assetId);
        }
        Path rawDir = registry.pluginsRoot().resolve(assetId);
        if (Files.isSymbolicLink(rawDir)) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "IDENTITY_PLUGIN_INVALID",
                    "Symbolic link is not allowed as an identity plugin directory: " + assetId);
        }
        Path dir;
        try {
            dir = MarketPluginDirectory.resolvePluginChild(registry.pluginsRoot(), assetId);
        } catch (IllegalArgumentException e) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "IDENTITY_PLUGIN_INVALID", e.getMessage());
        }
        if (!Files.isDirectory(dir, LinkOption.NOFOLLOW_LINKS)) {
            throw new PlatformRefusalException(HttpStatus.NOT_FOUND, "IDENTITY_PLUGIN_NOT_FOUND",
                    "Identity plugin directory not found: " + assetId);
        }

        AdoptableDirectory asset = describeAdoptable(assetId, dir);
        List<PluginIssue> issues = new ArrayList<>();
        List<PluginIssue> impacts = new ArrayList<>();

        if (!installations.findByProduct(null, PRODUCT_KIND, assetId).isEmpty()) {
            issues.add(new PluginIssue("MARKET_ALREADY_MANAGED",
                    "Identity plugin '" + assetId + "' is already managed by the market.", assetId, null));
        }
        if (!installations.findByMarketId(null, input.marketId()).isEmpty()) {
            issues.add(new PluginIssue("MARKET_ALREADY_INSTALLED",
                    "Market package " + input.marketId() + " is already installed in deployment scope.",
                    input.marketId(), null));
        }

        String expectedPluginId = expectedPluginIdFromMarketId(input.marketId());
        if (!assetId.equals(expectedPluginId)) {
            issues.add(new PluginIssue("MARKET_ADOPT_MISMATCH",
                    "Market package plugin ID '" + expectedPluginId + "' does not match live directory '" + assetId + "'.",
                    assetId, null));
        }
        if (!Objects.equals(asset.digest(), input.checksum())) {
            issues.add(new PluginIssue("MARKET_ADOPT_MISMATCH",
                    "Live identity plugin directory payload checksum does not match the selected market artifact.",
                    assetId, null));
        }
        if (!asset.spiCompatible()) {
            DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(dir, IdentityPluginRegistry.CONTRACT);
            issues.add(new PluginIssue(
                    disk.incompatibleApiVersion() ? "IDENTITY_PLUGIN_INCOMPATIBLE_API" : "IDENTITY_PLUGIN_INVALID",
                    disk.problem() != null ? disk.problem()
                            : "Identity plugin directory must declare exactly one valid IdentityPlugin SPI provider.",
                    assetId, null));
        }

        if (issues.isEmpty()) {
            impacts.add(new PluginIssue("MARKET_ADOPT_READY",
                    "Matched live identity plugin '" + assetId + "' with " + input.marketId() + "@" + input.version()
                            + ". Existing plugin directory and identity-plugins.yaml configuration will be preserved.",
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
                    input.assetId(), artifact.id(), artifact.version(), artifact.checksum()));
            if (!Objects.equals(check.asset().digest(), input.expectedChecksum())) {
                throw new PlatformRefusalException(HttpStatus.CONFLICT, "REVISION_CONFLICT",
                        "Identity plugin directory changed before adoption completed: " + input.assetId());
            }
            if (!check.issues().isEmpty()) {
                PluginIssue first = check.issues().getFirst();
                throw new Failure(HttpStatus.CONFLICT, first.code(), first.message(), check.issues());
            }
            Facts facts = buildFacts(artifact, check.asset().assetId());
            return installations.create(new Installation(artifact.instanceId(), null, facts));
        } finally {
            fsLock.unlock();
        }
    }

    private void verifyLiveDirectoryMatchesInstallation(
            String pluginId,
            Installation installation,
            List<PluginIssue> issues) {
        Path rawDir = registry.pluginsRoot().resolve(pluginId);
        if (Files.isSymbolicLink(rawDir)) {
            issues.add(new PluginIssue(
                    "MARKET_DIRECTORY_MODIFIED",
                    "Live identity plugin path '" + pluginId + "' is a symbolic link and does not match the recorded market installation.",
                    pluginId,
                    "Inspect identity-plugins/" + pluginId + " on disk and reconcile the stale market association before uninstalling.",
                    Map.of("kind", MARKET_KIND, "pluginId", pluginId, "reason", "symlink")));
            return;
        }
        DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(rawDir, IdentityPluginRegistry.CONTRACT);
        if (!disk.readable()) {
            issues.add(new PluginIssue(
                    "MARKET_DIRECTORY_MODIFIED",
                    "Cannot verify live identity plugin directory '" + pluginId + "' against the recorded market installation: "
                            + disk.problem(),
                    pluginId,
                    "Inspect permissions and contents of identity-plugins/" + pluginId + " before uninstalling.",
                    Map.of("kind", MARKET_KIND, "pluginId", pluginId, "reason", "unreadable")));
            return;
        }
        if (!disk.exists()) {
            return;
        }
        if (!Objects.equals(disk.checksum(), installation.facts().checksum())
                || (disk.marketId() != null && !disk.marketId().equals(installation.facts().id()))) {
            issues.add(new PluginIssue(
                    "MARKET_DIRECTORY_MODIFIED",
                    "Live identity plugin directory '" + pluginId + "' was modified or replaced outside the market "
                            + "(does not match recorded installation " + installation.facts().id() + "@"
                            + installation.facts().version() + "); refusing to delete it blindly.",
                    pluginId,
                    "Inspect identity-plugins/" + pluginId + " on disk and reconcile or replace the stale market association before uninstalling.",
                    Map.of("kind", MARKET_KIND, "pluginId", pluginId, "reason", "modified",
                            "marketId", installation.facts().id(), "version", installation.facts().version())));
        }
    }

    private PluginRuntimeStatus safeRuntimeStatus(String pluginId) {
        try {
            return registry.runtimeStatus(pluginId);
        } catch (RuntimeException e) {
            log.warn("Committed identity plugin '{}' but failed to read live runtime status: {}",
                    pluginId, e.getMessage(), e);
            return null;
        }
    }

    private AdoptableDirectory describeAdoptable(String id, Path dir) {
        DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(dir, IdentityPluginRegistry.CONTRACT);
        PluginState state = findPluginState(id).orElse(null);
        String loadedVersion = state != null && state.description() != null ? state.description().pluginVersion() : null;
        String version = MarketPluginDirectory.firstNonBlank(disk.version(), loadedVersion);
        String label = MarketPluginDirectory.firstNonBlank(
                disk.title(),
                state != null && state.description() != null ? pickDisplayName(state.description().displayName()) : null,
                id);
        List<String> members = state == null
                ? List.of()
                : state.effectiveCapabilities().stream().map(Capability::wireName).sorted().toList();
        boolean spiCompatible = disk.readable() && disk.problem() == null && disk.providerClasses().size() == 1;
        return new AdoptableDirectory(
                id,
                label,
                version,
                disk.checksum(),
                members,
                disk.marketId(),
                disk.jarName(),
                disk.declaredApiVersion(),
                IdentityPluginApi.VERSION,
                spiCompatible);
    }

    private List<PluginIssue> findInUseReferences(String pluginId) {
        List<PluginIssue> issues = new ArrayList<>();
        Set<String> reportedCapabilities = new LinkedHashSet<>();

        // 1. Check active runtime state in IdentityPluginRegistry (in-memory login/redirect/directory handlers).
        PluginState liveState = findPluginState(pluginId).orElse(null);
        if (liveState != null && liveState.status() == LoadStatus.READY) {
            IdentityPluginConfig config = liveState.config();
            for (Capability cap : liveState.effectiveCapabilities()) {
                addCapabilityBlocker(pluginId, cap.wireName(), config, true, issues, reportedCapabilities);
            }
            if (liveState.effectiveCapabilities().isEmpty() && config != null && config.enabled()) {
                issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE",
                        "Identity plugin '" + pluginId + "' is actively loaded and enabled.",
                        "identity-plugins.yaml",
                        "Set enabled: false or remove this entry in identity-plugins.yaml and restart data-engine before uninstalling.",
                        Map.of("pluginId", pluginId, "capability", "enabled", "activeInMemory", "true")));
            }
        }

        // 2. Check live identity-plugins.yaml (via IdentityPluginRegistry's env-expanding parser) for enabled references.
        Optional<ConfiguredPluginSummary> configured = findEffectiveConfigEntry(pluginId);
        if (configured.isPresent() && configured.get().enabled()) {
            ConfiguredPluginSummary entry = configured.get();
            if (entry.allowedCapabilities().isEmpty()) {
                if (issues.isEmpty()) {
                    issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE",
                            "Identity plugin '" + pluginId + "' is enabled in identity-plugins.yaml.",
                            "identity-plugins.yaml",
                            "Set enabled: false or remove '" + pluginId + "' from identity-plugins.yaml and restart data-engine before uninstalling.",
                            Map.of("pluginId", pluginId, "capability", "enabled", "activeInMemory", "false")));
                }
            } else {
                for (Capability cap : entry.allowedCapabilities()) {
                    addCapabilityBlockerFromSummary(pluginId, cap.wireName(), entry, issues, reportedCapabilities);
                }
            }
        }
        return List.copyOf(issues);
    }

    private static void addCapabilityBlocker(
            String pluginId,
            String cap,
            IdentityPluginConfig config,
            boolean activeInMemory,
            List<PluginIssue> issues,
            Set<String> reported) {
        if (!reported.add(cap)) {
            return;
        }
        String suffix = activeInMemory ? " (active in running data-engine)" : " (enabled in identity-plugins.yaml)";
        String activeFlag = Boolean.toString(activeInMemory);
        switch (cap) {
            case "password" -> issues.add(new PluginIssue(
                    "IDENTITY_PLUGIN_IN_USE",
                    "Identity plugin '" + pluginId + "' is in use for system password login" + suffix + ".",
                    "identity-plugins.yaml:password",
                    "Disable password login for '" + pluginId + "' or switch to another login method in identity-plugins.yaml, then restart data-engine before uninstalling.",
                    Map.of("pluginId", pluginId, "capability", "password", "activeInMemory", activeFlag)));
            case "redirect" -> {
                String callbackPath = IdentityPluginRegistry.REDIRECT_PATH + "/" + pluginId + "/callback";
                issues.add(new PluginIssue(
                        "IDENTITY_PLUGIN_IN_USE",
                        "Identity plugin '" + pluginId + "' is in use for SSO redirect login and callback ("
                                + callbackPath + ")" + suffix + ".",
                        callbackPath,
                        "Disable redirect login for '" + pluginId + "' and remove external portal redirect links in identity-plugins.yaml, then restart data-engine before uninstalling.",
                        Map.of("pluginId", pluginId, "capability", "redirect", "callbackPath", callbackPath, "activeInMemory", activeFlag)));
            }
            case "directory" -> {
                Map<String, String> params = new LinkedHashMap<>();
                params.put("pluginId", pluginId);
                params.put("capability", "directory");
                params.put("activeInMemory", activeFlag);
                StringBuilder detail = new StringBuilder("Identity plugin '").append(pluginId)
                        .append("' is in use for directory synchronization");
                if (config != null && config.directoryPolicy() != null) {
                    String cron = config.directoryPolicy().cron();
                    if (cron != null && !cron.isBlank() && !"-".equals(cron)) {
                        detail.append(" (cron: ").append(cron).append(")");
                        params.put("cron", cron);
                    }
                    if (!config.directoryPolicy().targetDomainIds().isEmpty()) {
                        String domains = String.join(", ", config.directoryPolicy().targetDomainIds());
                        detail.append(" targeting domains ").append(domains);
                        params.put("targetDomains", domains);
                    }
                }
                detail.append(suffix).append(".");
                issues.add(new PluginIssue(
                        "IDENTITY_PLUGIN_IN_USE",
                        detail.toString(),
                        "identity-plugins.yaml:directory",
                        "Disable directory synchronization for '" + pluginId
                                + "' in identity-plugins.yaml and restart data-engine before uninstalling.",
                        Map.copyOf(params)));
            }
            default -> issues.add(new PluginIssue(
                    "IDENTITY_PLUGIN_IN_USE",
                    "Identity plugin '" + pluginId + "' is enabled with capability '" + cap + "'" + suffix + ".",
                    "identity-plugins.yaml",
                    "Disable '" + pluginId + "' in identity-plugins.yaml and restart data-engine before uninstalling.",
                    Map.of("pluginId", pluginId, "capability", cap, "activeInMemory", activeFlag)));
        }
    }

    private static void addCapabilityBlockerFromSummary(
            String pluginId,
            String cap,
            ConfiguredPluginSummary entry,
            List<PluginIssue> issues,
            Set<String> reported) {
        if (!reported.add(cap)) {
            return;
        }
        switch (cap) {
            case "password" -> issues.add(new PluginIssue(
                    "IDENTITY_PLUGIN_IN_USE",
                    "Identity plugin '" + pluginId + "' is enabled in identity-plugins.yaml for system password login.",
                    "identity-plugins.yaml:password",
                    "Disable password login for '" + pluginId + "' or switch to another login method in identity-plugins.yaml, then restart data-engine before uninstalling.",
                    Map.of("pluginId", pluginId, "capability", "password", "activeInMemory", "false")));
            case "redirect" -> {
                String callbackPath = IdentityPluginRegistry.REDIRECT_PATH + "/" + pluginId + "/callback";
                issues.add(new PluginIssue(
                        "IDENTITY_PLUGIN_IN_USE",
                        "Identity plugin '" + pluginId + "' is enabled in identity-plugins.yaml for SSO redirect login and callback ("
                                + callbackPath + ").",
                        callbackPath,
                        "Disable redirect login for '" + pluginId + "' in identity-plugins.yaml and restart data-engine before uninstalling.",
                        Map.of("pluginId", pluginId, "capability", "redirect", "callbackPath", callbackPath, "activeInMemory", "false")));
            }
            case "directory" -> {
                Map<String, String> params = new LinkedHashMap<>();
                params.put("pluginId", pluginId);
                params.put("capability", "directory");
                params.put("activeInMemory", "false");
                StringBuilder detail = new StringBuilder("Identity plugin '").append(pluginId)
                        .append("' is enabled in identity-plugins.yaml for directory synchronization");
                if (entry.directoryCron() != null && !entry.directoryCron().isBlank() && !"-".equals(entry.directoryCron())) {
                    detail.append(" (cron: ").append(entry.directoryCron()).append(")");
                    params.put("cron", entry.directoryCron());
                }
                if (!entry.targetDomainIds().isEmpty()) {
                    String domains = String.join(", ", entry.targetDomainIds());
                    detail.append(" targeting domains ").append(domains);
                    params.put("targetDomains", domains);
                }
                detail.append(".");
                issues.add(new PluginIssue(
                        "IDENTITY_PLUGIN_IN_USE",
                        detail.toString(),
                        "identity-plugins.yaml:directory",
                        "Disable directory synchronization for '" + pluginId
                                + "' in identity-plugins.yaml and restart data-engine before uninstalling.",
                        Map.copyOf(params)));
            }
            default -> issues.add(new PluginIssue(
                    "IDENTITY_PLUGIN_IN_USE",
                    "Identity plugin '" + pluginId + "' is enabled in identity-plugins.yaml (capability: " + cap + ").",
                    "identity-plugins.yaml",
                    "Disable '" + pluginId + "' in identity-plugins.yaml and restart data-engine before uninstalling.",
                    Map.of("pluginId", pluginId, "capability", cap, "activeInMemory", "false")));
        }
    }

    private Optional<ConfiguredPluginSummary> findEffectiveConfigEntry(String pluginId) {
        try {
            return registry.readLiveConfiguredSummary(pluginId);
        } catch (IOException e) {
            throw new PlatformRefusalException(HttpStatus.INTERNAL_SERVER_ERROR, "IDENTITY_CONFIG_UNREADABLE",
                    "Cannot read identity-plugins.yaml to verify active plugin references.");
        } catch (RuntimeException e) {
            throw new PlatformRefusalException(HttpStatus.CONFLICT, "IDENTITY_CONFIG_INVALID",
                    "Cannot parse identity-plugins.yaml to verify active plugin references: " + e.getMessage());
        }
    }

    private Optional<PluginState> findPluginState(String pluginId) {
        return registry.all().stream().filter(state -> pluginId.equals(state.id())).findFirst();
    }

    private static DirectoryInspection inspectUploadedFiles(Map<String, byte[]> files) {
        Path temp = null;
        try {
            temp = MarketPluginDirectory.writeTempInspectionDirectory("ontoplato-identity-preflight-", files);
            return ExternalJarLoader.inspectDirectoryReadOnly(temp, IdentityPluginRegistry.CONTRACT);
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot stage identity plugin for preflight inspection", e);
        } finally {
            MarketPluginDirectory.deleteRecursivelyQuietly(temp);
        }
    }

    private static Facts buildFacts(PackageFacts artifact, String pluginId) {
        List<Product> products = List.of(
                new Product(PRODUCT_KIND, pluginId, artifact.version(), "installed", pluginId));
        return new Facts(
                artifact.id(),
                artifact.title(),
                artifact.version(),
                artifact.platformRange(),
                artifact.checksum(),
                artifact.sourceLevel(),
                artifact.acquisition(),
                artifact.inputs() == null ? Map.of() : artifact.inputs(),
                products,
                List.of());
    }

    private static String ownedPluginId(Installation installation) {
        return installation.facts().products().stream()
                .filter(product -> PRODUCT_KIND.equals(product.kind()) && "installed".equals(product.ownership()))
                .map(Product::id)
                .findFirst()
                .orElse(null);
    }

    private static String expectedPluginIdFromMarketId(String marketId) {
        String[] parts = marketId.split(":", -1);
        return parts.length == 3 ? parts[2] : "";
    }

    private static String pickDisplayName(Map<String, String> names) {
        if (names == null || names.isEmpty()) {
            return null;
        }
        String en = names.get("en");
        if (en != null && !en.isBlank()) {
            return en;
        }
        return names.values().stream().filter(v -> v != null && !v.isBlank()).findFirst().orElse(null);
    }

    private static PlatformRefusalException badRequest(String message) {
        return new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message);
    }
}
