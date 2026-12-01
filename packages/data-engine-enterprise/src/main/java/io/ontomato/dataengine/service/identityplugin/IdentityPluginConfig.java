package io.ontomato.dataengine.service.identityplugin;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;

/**
 * 单个已登记身份插件的不可变运行期配置（刻意屏蔽 sharedSecret 的 toString 输出）。
 */
public final class IdentityPluginConfig {

    public static final int DEFAULT_MANIFEST_TIMEOUT_MS = 3000;
    public static final int DEFAULT_PASSWORD_TIMEOUT_MS = 5000;
    public static final int DEFAULT_DIRECTORY_TIMEOUT_MS = 60_000;
    public static final int MIN_SECRET_BYTES = 32;

    public record Timeouts(int manifestMs, int passwordMs, int directoryMs) {
        public static Timeouts defaults() {
            return new Timeouts(DEFAULT_MANIFEST_TIMEOUT_MS, DEFAULT_PASSWORD_TIMEOUT_MS, DEFAULT_DIRECTORY_TIMEOUT_MS);
        }

        public Timeouts {
            if (manifestMs <= 0 || passwordMs <= 0 || directoryMs <= 0) {
                throw new IllegalArgumentException("Plugin timeouts must be positive");
            }
        }
    }

    public record AuthPolicy(
            boolean autoProvision,
            Set<String> provisionDomainIds,
            Set<String> provisionRoleNames,
            Set<String> allowedDomains) {

        public static AuthPolicy defaults() {
            return new AuthPolicy(false, Set.of(), Set.of(), Set.of());
        }

        public AuthPolicy {
            provisionDomainIds = immutableSet(provisionDomainIds);
            provisionRoleNames = immutableSet(provisionRoleNames);
            allowedDomains = immutableSet(allowedDomains);
        }
    }

    public record DirectoryPolicy(
            String cron,
            Set<String> targetDomainIds,
            boolean allowGlobalAccountDelete,
            boolean allowDomainMembershipRevoke) {

        public static DirectoryPolicy defaults() {
            return new DirectoryPolicy("-", Set.of(), false, false);
        }

        public DirectoryPolicy {
            cron = (cron == null || cron.isBlank()) ? "-" : cron.trim();
            targetDomainIds = immutableSet(targetDomainIds);
        }
    }

    private final String id;
    private final boolean enabled;
    private final String baseUrl;
    private final String sharedSecret;
    private final int order;
    private final Set<Capability> allowedCapabilities;
    private final Timeouts timeouts;
    private final AuthPolicy authPolicy;
    private final DirectoryPolicy directoryPolicy;

    public IdentityPluginConfig(
            String id,
            boolean enabled,
            String baseUrl,
            String sharedSecret,
            int order,
            Set<Capability> allowedCapabilities,
            Timeouts timeouts,
            AuthPolicy authPolicy,
            DirectoryPolicy directoryPolicy) {
        if (id == null || !IdentityPluginContract.PLUGIN_ID_PATTERN.matcher(id).matches()) {
            throw new IllegalStateException("Invalid identity plugin id: " + id);
        }
        this.id = id;
        this.enabled = enabled;
        this.baseUrl = validateBaseUrl(id, baseUrl);
        this.sharedSecret = validateSecret(id, enabled, sharedSecret);
        this.order = order;
        this.allowedCapabilities = allowedCapabilities == null
                ? Set.of()
                : Collections.unmodifiableSet(new LinkedHashSet<>(allowedCapabilities));
        if (enabled && this.allowedCapabilities.isEmpty()) {
            throw new IllegalStateException("Enabled identity plugin [" + id + "] must declare at least one allowedCapability");
        }
        this.timeouts = timeouts == null ? Timeouts.defaults() : timeouts;
        this.authPolicy = authPolicy == null ? AuthPolicy.defaults() : authPolicy;
        this.directoryPolicy = directoryPolicy == null ? DirectoryPolicy.defaults() : directoryPolicy;
    }

    public String id() { return id; }
    public boolean enabled() { return enabled; }
    public String baseUrl() { return baseUrl; }
    public String sharedSecret() { return sharedSecret; }
    public int order() { return order; }
    public Set<Capability> allowedCapabilities() { return allowedCapabilities; }
    public boolean allows(Capability capability) { return enabled && allowedCapabilities.contains(capability); }
    public Timeouts timeouts() { return timeouts; }
    public AuthPolicy authPolicy() { return authPolicy; }
    public DirectoryPolicy directoryPolicy() { return directoryPolicy; }

    @Override
    public String toString() {
        return "IdentityPluginConfig{id='" + id + "', enabled=" + enabled
                + ", baseUrl='" + baseUrl + "', order=" + order
                + ", allowedCapabilities=" + allowedCapabilities + "}";
    }

    private static String validateBaseUrl(String id, String raw) {
        if (raw == null || raw.isBlank()) {
            throw new IllegalStateException("Identity plugin [" + id + "] baseUrl is required");
        }
        URI uri;
        try {
            uri = URI.create(raw.trim());
        } catch (IllegalArgumentException e) {
            throw new IllegalStateException("Identity plugin [" + id + "] baseUrl is invalid: " + raw, e);
        }
        String scheme = uri.getScheme();
        if (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme)) {
            throw new IllegalStateException("Identity plugin [" + id + "] baseUrl must use http or https");
        }
        if (uri.getHost() == null || uri.getHost().isBlank()) {
            throw new IllegalStateException("Identity plugin [" + id + "] baseUrl must include host");
        }
        if (uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null) {
            throw new IllegalStateException("Identity plugin [" + id + "] baseUrl must not include userinfo, query or fragment");
        }
        String normalized = raw.trim();
        while (normalized.endsWith("/")) {
            normalized = normalized.substring(0, normalized.length() - 1);
        }
        return normalized;
    }

    private static String validateSecret(String id, boolean enabled, String secret) {
        if (!enabled) {
            return secret == null ? "" : secret;
        }
        if (secret == null || secret.getBytes(StandardCharsets.UTF_8).length < MIN_SECRET_BYTES) {
            throw new IllegalStateException("Identity plugin [" + id + "] sharedSecret must be at least "
                    + MIN_SECRET_BYTES + " bytes");
        }
        return secret;
    }

    private static Set<String> immutableSet(Set<String> input) {
        if (input == null || input.isEmpty()) {
            return Set.of();
        }
        LinkedHashSet<String> cleaned = new LinkedHashSet<>();
        for (String v : input) {
            if (v != null && !v.isBlank()) {
                cleaned.add(v.trim());
            }
        }
        return Collections.unmodifiableSet(cleaned);
    }

    static Set<String> toStringSet(List<String> input) {
        if (input == null || input.isEmpty()) {
            return Set.of();
        }
        LinkedHashSet<String> cleaned = new LinkedHashSet<>();
        for (String v : input) {
            if (v != null && !v.isBlank()) {
                cleaned.add(v.trim());
            }
        }
        return cleaned;
    }

    @Override
    public boolean equals(Object o) {
        return o instanceof IdentityPluginConfig other && Objects.equals(id, other.id);
    }

    @Override
    public int hashCode() {
        return Objects.hash(id);
    }
}
