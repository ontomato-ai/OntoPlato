package io.ontomato.dataengine.service.identityplugin;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.identity.spi.IdentityPluginApi;
import io.ontomato.dataengine.plugins.ExternalJarLoader.DirectoryInspection;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginFailure;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginIssue;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.ConfiguredPluginSummary;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.LoadStatus;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.PluginState;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.locks.ReentrantLock;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

/**
 * Deployment-scoped market owner for external Java identity plugins.
 * Manages {@code identity-plugins/<id>/} (with {@code ontoplato-market.json} as single source of truth);
 * never writes {@code identity-plugins.yaml}, {@code .env} credentials, or {@code market_installation} rows.
 */
@Slf4j
@Service
public class IdentityPluginMarketService {
    public static final String MARKET_KIND = "identity-plugin";

    private final IdentityPluginRegistry registry;
    private final ReentrantLock fsLock = new ReentrantLock();

    public IdentityPluginMarketService(IdentityPluginRegistry registry) {
        this.registry = registry;
    }

    public record RuntimeReport(int expectedApiVersion, List<PluginRuntimeStatus> plugins) {}

    public record PreflightInput(String pluginId, String marketId, String version, String checksum, boolean replacing) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PreflightResult(String pluginId, String jarName, String declaredApiVersion, int expectedApiVersion,
            List<String> providerClasses, boolean configuredInYaml, List<String> configuredCapabilities,
            List<PluginIssue> issues, List<PluginIssue> impacts) {}

    public record SaveInput(String pluginId, String marketId, String version, String checksum,
            String manifestJson, boolean replacing) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record SaveResult(PluginRuntimeStatus runtime, boolean restartRequired) {}

    public record UninstallPreflightResult(String pluginId, List<PluginIssue> issues, List<PluginIssue> impacts) {}

    public RuntimeReport runtimeReport() {
        return new RuntimeReport(IdentityPluginApi.VERSION, registry.runtimeStatuses());
    }

    public PreflightResult preflight(PreflightInput input, Map<String, byte[]> files) {
        if (input == null || input.pluginId() == null || input.marketId() == null || input.checksum() == null) {
            throw badRequest("pluginId, marketId, and checksum are required.");
        }
        String pluginId = input.pluginId().trim();
        List<PluginIssue> issues = new ArrayList<>();
        if (!MarketPluginDirectory.isValidIdentityPluginId(pluginId)) {
            issues.add(new PluginIssue("IDENTITY_PLUGIN_ID_INVALID",
                    "Invalid identity plugin ID '" + pluginId + "'. Must match " + IdentityPluginConfig.ID_PATTERN + ".",
                    pluginId, null));
            return emptyPreflight(pluginId, issues);
        }
        if (!MarketPluginDirectory.validateUploadedFiles(pluginId, "IDENTITY_PLUGIN_INVALID", input.checksum(), files, issues)) {
            return emptyPreflight(pluginId, issues);
        }

        DirectoryInspection inspection = MarketPluginDirectory.inspectUploadedFiles(
                "ontoplato-identity-preflight-", IdentityPluginRegistry.CONTRACT, files);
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
                            + IdentityPluginRegistry.CONTRACT.serviceResource() + ", found " + inspection.providerClasses().size() + ".",
                    inspection.jarName(), null));
        }

        MarketPluginDirectory.checkInstallOrUpgradeSlot(
                registry.pluginsRoot(), pluginId, input.marketId(), input.replacing(),
                MARKET_KIND, "IDENTITY_PLUGIN_INVALID", issues);

        Optional<ConfiguredPluginSummary> configured = findEffectiveConfigEntry(pluginId);
        boolean configuredInYaml = configured.isPresent();
        List<String> configuredCapabilities = configured
                .map(entry -> entry.allowedCapabilities().stream().map(Capability::wireName).sorted().toList())
                .orElse(List.of());
        PluginIssue impact = configuredInYaml
                ? new PluginIssue("IDENTITY_PLUGIN_CONFIG_PRESERVED",
                        "Existing identity-plugins.yaml entry for '" + pluginId
                                + "' will be preserved. Restart data-engine for the new plugin files to take effect.",
                        pluginId, null, Map.of("pluginId", pluginId))
                : new PluginIssue("IDENTITY_PLUGIN_RESTART_REQUIRED",
                        "Plugin files will be written to identity-plugins/" + pluginId
                                + "/. Register the plugin in identity-plugins.yaml and restart data-engine to activate it.",
                        pluginId, null, Map.of("pluginId", pluginId));

        return new PreflightResult(pluginId, inspection.jarName(), inspection.declaredApiVersion(),
                IdentityPluginApi.VERSION, inspection.providerClasses(), configuredInYaml, configuredCapabilities,
                List.copyOf(issues), List.of(impact));
    }

    public SaveResult marketSave(SaveInput input, Map<String, byte[]> files) {
        if (input == null || input.pluginId() == null || input.marketId() == null
                || input.checksum() == null || input.manifestJson() == null || input.manifestJson().isBlank()) {
            throw badRequest("pluginId, marketId, checksum, and manifestJson are required.");
        }
        fsLock.lock();
        try {
            PreflightResult check = preflight(
                    new PreflightInput(input.pluginId(), input.marketId(), input.version(), input.checksum(), input.replacing()),
                    files);
            if (!check.issues().isEmpty()) {
                PluginIssue first = check.issues().getFirst();
                HttpStatus status = first.code().startsWith("MARKET_") ? HttpStatus.CONFLICT : HttpStatus.UNPROCESSABLE_ENTITY;
                throw new PluginFailure(status, first.code(), first.message(), check.issues());
            }
            try {
                MarketPluginDirectory.replaceDirectory(registry.pluginsRoot(), check.pluginId(), files, input.manifestJson());
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot write identity plugin directory " + check.pluginId(), e);
            }
            return new SaveResult(safeRuntimeStatus(check.pluginId()), true);
        } finally {
            fsLock.unlock();
        }
    }

    public UninstallPreflightResult preflightUninstall(String pluginId, String expectedMarketId) {
        String trimmed = requireValidPluginId(pluginId);
        MarketPluginDirectory.requireManagedDirectoryForUninstall(
                registry.pluginsRoot(), trimmed, expectedMarketId, IdentityPluginRegistry.CONTRACT);

        List<PluginIssue> issues = findInUseReferences(trimmed);
        List<PluginIssue> impacts = List.of(new PluginIssue(
                "IDENTITY_PLUGIN_REMOVE_DIRECTORY",
                "Directory identity-plugins/" + trimmed
                        + "/ will be removed. identity-plugins.yaml and .env credentials are left untouched; "
                        + "restart data-engine to unload the plugin.",
                trimmed, null, Map.of("pluginId", trimmed)));
        return new UninstallPreflightResult(trimmed, List.copyOf(issues), impacts);
    }

    public void marketDelete(String pluginId, String expectedMarketId) {
        String trimmed = requireValidPluginId(pluginId);
        fsLock.lock();
        try {
            UninstallPreflightResult check = preflightUninstall(trimmed, expectedMarketId);
            if (!check.issues().isEmpty()) {
                throw new PluginFailure(HttpStatus.CONFLICT, "OBJECT_IN_USE",
                        check.issues().getFirst().message(), check.issues());
            }
            try {
                MarketPluginDirectory.removeDirectory(registry.pluginsRoot(), trimmed);
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot remove identity plugin directory " + trimmed, e);
            }
        } finally {
            fsLock.unlock();
        }
    }

    private List<PluginIssue> findInUseReferences(String pluginId) {
        List<PluginIssue> issues = new ArrayList<>();
        Set<String> reported = new LinkedHashSet<>();

        PluginState live = registry.all().stream().filter(s -> pluginId.equals(s.id())).findFirst().orElse(null);
        if (live != null && live.status() == LoadStatus.READY) {
            IdentityPluginConfig config = live.config();
            String cron = config != null && config.directoryPolicy() != null ? config.directoryPolicy().cron() : null;
            Set<String> domains = config != null && config.directoryPolicy() != null
                    ? config.directoryPolicy().targetDomainIds() : Set.of();
            for (Capability cap : live.effectiveCapabilities()) {
                addCapabilityBlocker(pluginId, cap.wireName(), cron, domains, true, issues, reported);
            }
            if (live.effectiveCapabilities().isEmpty() && config != null && config.enabled()) {
                issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE",
                        "Identity plugin '" + pluginId + "' is actively loaded and enabled.",
                        "identity-plugins.yaml",
                        "Set enabled: false or remove this entry in identity-plugins.yaml and restart data-engine before uninstalling.",
                        Map.of("pluginId", pluginId, "capability", "enabled", "activeInMemory", "true")));
            }
        }

        Optional<ConfiguredPluginSummary> configured = findEffectiveConfigEntry(pluginId);
        if (configured.isPresent() && configured.get().enabled()) {
            ConfiguredPluginSummary entry = configured.get();
            if (entry.allowedCapabilities().isEmpty() && issues.isEmpty()) {
                issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE",
                        "Identity plugin '" + pluginId + "' is enabled in identity-plugins.yaml.",
                        "identity-plugins.yaml",
                        "Set enabled: false or remove '" + pluginId + "' from identity-plugins.yaml and restart data-engine before uninstalling.",
                        Map.of("pluginId", pluginId, "capability", "enabled", "activeInMemory", "false")));
            } else {
                for (Capability cap : entry.allowedCapabilities()) {
                    addCapabilityBlocker(pluginId, cap.wireName(), entry.directoryCron(), entry.targetDomainIds(),
                            false, issues, reported);
                }
            }
        }
        return List.copyOf(issues);
    }

    private static void addCapabilityBlocker(
            String pluginId, String cap, String cron, Set<String> targetDomainIds,
            boolean activeInMemory, List<PluginIssue> issues, Set<String> reported) {
        if (!reported.add(cap)) return;
        String suffix = activeInMemory ? " (active in running data-engine)" : " (enabled in identity-plugins.yaml)";
        String activeFlag = Boolean.toString(activeInMemory);
        switch (cap) {
            case "password" -> issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE",
                    "Identity plugin '" + pluginId + "' is in use for system password login" + suffix + ".",
                    "identity-plugins.yaml:password",
                    "Disable password login for '" + pluginId + "' or switch to another login method in identity-plugins.yaml, then restart data-engine before uninstalling.",
                    Map.of("pluginId", pluginId, "capability", "password", "activeInMemory", activeFlag)));
            case "redirect" -> {
                String callbackPath = IdentityPluginRegistry.REDIRECT_PATH + "/" + pluginId + "/callback";
                issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE",
                        "Identity plugin '" + pluginId + "' is in use for SSO redirect login and callback (" + callbackPath + ")" + suffix + ".",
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
                if (cron != null && !cron.isBlank() && !"-".equals(cron)) {
                    detail.append(" (cron: ").append(cron).append(")");
                    params.put("cron", cron);
                }
                if (targetDomainIds != null && !targetDomainIds.isEmpty()) {
                    String domains = String.join(", ", targetDomainIds);
                    detail.append(" targeting domains ").append(domains);
                    params.put("targetDomains", domains);
                }
                detail.append(suffix).append(".");
                issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE", detail.toString(), "identity-plugins.yaml:directory",
                        "Disable directory synchronization for '" + pluginId + "' in identity-plugins.yaml and restart data-engine before uninstalling.",
                        Map.copyOf(params)));
            }
            default -> issues.add(new PluginIssue("IDENTITY_PLUGIN_IN_USE",
                    "Identity plugin '" + pluginId + "' is enabled with capability '" + cap + "'" + suffix + ".",
                    "identity-plugins.yaml",
                    "Disable '" + pluginId + "' in identity-plugins.yaml and restart data-engine before uninstalling.",
                    Map.of("pluginId", pluginId, "capability", cap, "activeInMemory", activeFlag)));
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

    private PluginRuntimeStatus safeRuntimeStatus(String pluginId) {
        try {
            return registry.runtimeStatus(pluginId);
        } catch (RuntimeException e) {
            log.warn("Committed identity plugin '{}' but failed to read live runtime status: {}", pluginId, e.getMessage(), e);
            return null;
        }
    }

    private static PreflightResult emptyPreflight(String pluginId, List<PluginIssue> issues) {
        return new PreflightResult(pluginId, null, null, IdentityPluginApi.VERSION, List.of(),
                false, List.of(), List.copyOf(issues), List.of());
    }

    private static String requireValidPluginId(String pluginId) {
        if (pluginId == null || pluginId.isBlank()) throw badRequest("pluginId is required.");
        String trimmed = pluginId.trim();
        if (!MarketPluginDirectory.isValidIdentityPluginId(trimmed)) {
            throw badRequest("Invalid identity plugin ID: " + trimmed);
        }
        return trimmed;
    }

    private static PlatformRefusalException badRequest(String message) {
        return new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", message);
    }
}
