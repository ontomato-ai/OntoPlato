package io.ontomato.dataengine.service.identityplugin;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import io.ontomato.dataengine.identity.spi.IdentityPlugin.Description;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.Icon;

public final class IdentityPluginViews {
    private static final Set<String> BUILTIN_ICONS = Set.of("shield", "key", "building", "globe", "lock", "users");
    private static final Pattern RASTER = Pattern.compile("^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$");

    private IdentityPluginViews() {}

    public record PublicRedirectProvider(String id, Map<String, String> displayName, Map<String, String> buttonLabel,
            Icon icon, String entryUrl, boolean supportsRedirectParam) {}

    public record PublicProvidersView(boolean hasPasswordPlugin, List<PublicRedirectProvider> redirectProviders) {}

    static void validate(Description description) {
        Icon icon = description.icon();
        if (icon == null) {
            return;
        }
        boolean valid = switch (icon.type()) {
            case "builtin" -> BUILTIN_ICONS.contains(icon.name());
            case "dataUrl" -> icon.dataUrl() != null && icon.dataUrl().length() <= 45_000
                    && RASTER.matcher(icon.dataUrl()).matches();
            default -> false;
        };
        if (!valid) {
            throw new IllegalArgumentException("Invalid identity plugin icon");
        }
    }

    public record SyncSkippedItem(String who, String domainId, String reason) {}

    public record DomainSyncReport(
            String domainId,
            String status,
            int organizationsCreated,
            int organizationsDeleted,
            int accountsCreated,
            int accountsJoined,
            int membershipsChanged,
            int attributesChanged,
            int domainMembershipsRevoked,
            List<List<String>> orgsWithoutRoleGrants,
            List<String> warnings,
            List<SyncSkippedItem> skipped,
            String error) {}

    public record DirectorySyncReport(
            String runId,
            String pluginId,
            String mode,
            String status,
            String snapshotId,
            String startedAt,
            String finishedAt,
            List<DomainSyncReport> domains,
            int globalAccountsDeleted,
            List<String> warnings,
            List<SyncSkippedItem> skipped,
            String errorCode,
            String errorMessage) {}

    public record SyncRunRecord(
            String runId,
            String pluginId,
            String mode,
            String triggerSource,
            String triggeredBy,
            String snapshotId,
            String status,
            long startedAtEpochMs,
            long finishedAtEpochMs,
            String summaryJson,
            String errorCode,
            String errorMessage) {}

}
