package io.ontomato.dataengine.service.identityplugin;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import com.fasterxml.jackson.annotation.JsonInclude;

/**
 * 统一身份插件（认证与目录同步）HTTP 契约 v1 常量、类型与校验工具。
 */
public final class IdentityPluginContract {

    public static final String CONTRACT_VERSION = "v1";

    public static final String HEADER_CONTRACT_VERSION = "X-Ontomato-Contract-Version";
    public static final String HEADER_PLUGIN_ID = "X-Ontomato-Plugin-Id";
    public static final String HEADER_TIMESTAMP = "X-Ontomato-Timestamp";
    public static final String HEADER_NONCE = "X-Ontomato-Nonce";
    public static final String HEADER_SIGNATURE = "X-Ontomato-Signature";

    public static final Pattern PLUGIN_ID_PATTERN = Pattern.compile("^[a-z0-9][a-z0-9-]{1,62}$");

    /** 仅允许安全内置图标名或受限的栅格 dataUrl，严禁原始 SVG/HTML 防 XSS。 */
    public static final Set<String> BUILTIN_ICONS = Set.of("shield", "key", "building", "globe", "lock", "users");
    public static final Pattern SAFE_RASTER_DATA_URL = Pattern.compile(
            "^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$");
    /** 解码后 ≤ 32 KB 的 Base64 上限（含前缀）。 */
    public static final int MAX_ICON_DATA_URL_LENGTH = 45_000;
    public static final int MAX_REDIRECT_PATH_LENGTH = 2048;

    private IdentityPluginContract() {}

    public enum Capability {
        PASSWORD("password"),
        REDIRECT("redirect"),
        DIRECTORY("directory");

        private final String wireName;

        Capability(String wireName) {
            this.wireName = wireName;
        }

        public String wireName() {
            return wireName;
        }

        public static Capability fromWire(String raw) {
            if (raw == null || raw.isBlank()) {
                throw new IllegalArgumentException("Capability must not be blank");
            }
            String normalized = raw.trim().toLowerCase(Locale.ROOT);
            for (Capability c : values()) {
                if (c.wireName.equals(normalized)) {
                    return c;
                }
            }
            throw new IllegalArgumentException("Unsupported capability: " + raw);
        }
    }

    /** 外部身份申报资料（不含域、角色或权限声明；仅首创开户时读取资料字段）。 */
    public record VerifiedExternalIdentity(
            String loginCode,
            String userName,
            String email,
            String mobileNumber,
            String imsAddress,
            String notes) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PluginIcon(String type, String name, String dataUrl) {
        public void validate() {
            if ("builtin".equals(type)) {
                if (name == null || !BUILTIN_ICONS.contains(name)) {
                    throw new IllegalArgumentException("Unsupported builtin icon: " + name);
                }
                return;
            }
            if ("dataUrl".equals(type)) {
                if (dataUrl == null || dataUrl.length() > MAX_ICON_DATA_URL_LENGTH
                        || !SAFE_RASTER_DATA_URL.matcher(dataUrl).matches()) {
                    throw new IllegalArgumentException("Icon dataUrl must be png/jpeg/webp base64 within 32KB");
                }
                return;
            }
            throw new IllegalArgumentException("Unsupported icon type: " + type);
        }
    }

    public record RedirectManifest(
            String entryPath,
            Map<String, String> buttonLabel,
            boolean supportsRedirectParam) {}

    public record DirectoryManifest(Map<String, String> description) {}

    public record PluginManifest(
            String contractVersion,
            String pluginVersion,
            String id,
            Map<String, String> displayName,
            PluginIcon icon,
            Set<Capability> capabilities,
            RedirectManifest redirect,
            DirectoryManifest directory) {}

    public record ClientContext(String ip, String userAgent, String locale) {}

    public record PasswordAuthResult(
            boolean authenticated,
            VerifiedExternalIdentity identity,
            String errorCode,
            String message) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PublicRedirectProvider(
            String id,
            Map<String, String> displayName,
            Map<String, String> buttonLabel,
            PluginIcon icon,
            String entryUrl,
            boolean supportsRedirectParam) {}

    public record PublicProvidersView(
            boolean hasPasswordPlugin,
            List<PublicRedirectProvider> redirectProviders) {}

    public enum AbsencePolicy {
        IGNORE("ignore"),
        REVOKE_DOMAIN("revoke_domain");

        private final String wireName;

        AbsencePolicy(String wireName) {
            this.wireName = wireName;
        }

        public String wireName() {
            return wireName;
        }

        public static AbsencePolicy fromWire(String raw) {
            if (raw == null || raw.isBlank()) {
                return IGNORE;
            }
            for (AbsencePolicy policy : values()) {
                if (policy.wireName.equals(raw.trim())) {
                    return policy;
                }
            }
            throw new IllegalArgumentException("Unsupported absencePolicy: " + raw);
        }
    }

    public enum DepartureMatchBy {
        LOGIN_CODE("loginCode"),
        USER_NAME("userName");

        private final String wireName;

        DepartureMatchBy(String wireName) {
            this.wireName = wireName;
        }

        public String wireName() {
            return wireName;
        }

        public static DepartureMatchBy fromWire(String raw) {
            if (raw == null || raw.isBlank()) {
                return LOGIN_CODE;
            }
            for (DepartureMatchBy matchBy : values()) {
                if (matchBy.wireName.equals(raw.trim())) {
                    return matchBy;
                }
            }
            throw new IllegalArgumentException("Unsupported globalDepartures matchBy: " + raw);
        }
    }

    public record ManagedScope(
            List<List<String>> rootOrgPaths,
            List<String> managedAttributeKeys,
            AbsencePolicy absencePolicy) {}

    public record SnapshotOrganization(List<String> path) {}

    public record SnapshotMember(
            String loginCode,
            VerifiedExternalIdentity profile,
            List<List<String>> orgPaths,
            Map<String, List<String>> attributes) {}

    public record PluginSkipped(String who, String reason) {}

    public record DomainDirectorySnapshot(
            String domainId,
            ManagedScope managedScope,
            List<SnapshotOrganization> organizations,
            List<SnapshotMember> members,
            List<PluginSkipped> skipped) {}

    public record GlobalDeparture(DepartureMatchBy matchBy, String loginCode, String userName) {}

    public record DirectorySnapshot(
            String contractVersion,
            String snapshotId,
            String generatedAt,
            List<DomainDirectorySnapshot> domains,
            List<GlobalDeparture> globalDepartures,
            List<PluginSkipped> skipped) {}

    public record SyncSkippedItem(String who, String domainId, String reason) {}

    public record DomainSyncReport(
            String domainId,
            String status,
            int organizationsCreated,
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

    /** 判断路径 path 是否落在任一受管根路径 rootOrgPaths 之下（空根路径 [] 匹配任意非空路径）。 */
    public static boolean isPathUnderAnyRoot(List<String> path, List<List<String>> rootOrgPaths) {
        if (path == null || path.isEmpty() || rootOrgPaths == null || rootOrgPaths.isEmpty()) {
            return false;
        }
        for (List<String> root : rootOrgPaths) {
            if (root == null) {
                continue;
            }
            if (root.isEmpty()) {
                return true;
            }
            if (path.size() >= root.size() && path.subList(0, root.size()).equals(root)) {
                return true;
            }
        }
        return false;
    }

    /**
     * 校验站内相对回跳路径：必须以单个 `/` 开头，拒绝 `//`、反斜杠、控制字符与外部 scheme。
     */
    public static boolean isSafeRelativeRedirect(String value) {
        if (value == null || value.isEmpty() || value.length() > MAX_REDIRECT_PATH_LENGTH) {
            return false;
        }
        if (!value.startsWith("/") || value.startsWith("//")) {
            return false;
        }
        if (value.indexOf('\\') >= 0) {
            return false;
        }
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            if (ch < 0x20 || ch == 0x7f) {
                return false;
            }
        }
        return true;
    }

    /** 校验跳转入口相对路径：必须以 `/` 开头，不含 `..`、`?`、`#`、`//` 及控制字符。 */
    public static boolean isValidEntryPath(String entryPath) {
        if (entryPath == null || entryPath.isBlank() || !entryPath.startsWith("/") || entryPath.contains("//")) {
            return false;
        }
        if (entryPath.indexOf('?') >= 0 || entryPath.indexOf('#') >= 0 || entryPath.indexOf('\\') >= 0) {
            return false;
        }
        for (int i = 0; i < entryPath.length(); i++) {
            char ch = entryPath.charAt(i);
            if (ch < 0x20 || ch == 0x7f) {
                return false;
            }
        }
        for (String seg : entryPath.split("/")) {
            if (".".equals(seg) || "..".equals(seg)) {
                return false;
            }
        }
        return true;
    }

    /** 统一插件契约异常（携带 HTTP 状态码、机器错误码与可重试标记）。 */
    public static class IdentityPluginException extends RuntimeException {
        private final int httpStatus;
        private final String errorCode;
        private final boolean retryable;

        public IdentityPluginException(int httpStatus, String errorCode, String message, boolean retryable) {
            super(message);
            this.httpStatus = httpStatus;
            this.errorCode = errorCode;
            this.retryable = retryable;
        }

        public IdentityPluginException(int httpStatus, String errorCode, String message, boolean retryable, Throwable cause) {
            super(message, cause);
            this.httpStatus = httpStatus;
            this.errorCode = errorCode;
            this.retryable = retryable;
        }

        public int httpStatus() {
            return httpStatus;
        }

        public String errorCode() {
            return errorCode;
        }

        public boolean retryable() {
            return retryable;
        }
    }
}
