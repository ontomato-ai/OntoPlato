package io.ontomato.dataengine.service.identityplugin;

import java.net.URI;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** Parsed deployment settings. Plugin-owned values are kept out of diagnostics. */
public final class IdentityPluginConfig {
    public static final String ID_PATTERN = "[a-z0-9][a-z0-9-]{1,62}";
    private static final Pattern ID = Pattern.compile(ID_PATTERN);

    public enum Capability {
        PASSWORD, REDIRECT, DIRECTORY;

        public String wireName() { return name().toLowerCase(Locale.ROOT); }
    }

    public record Timeouts(int createMs, int passwordMs, int beginLoginMs, int completeLoginMs, int directoryMs) {
        public static Timeouts defaults() { return new Timeouts(5000, 5000, 5000, 10_000, 60_000); }

        public Timeouts {
            if (createMs <= 0 || passwordMs <= 0 || beginLoginMs <= 0 || completeLoginMs <= 0 || directoryMs <= 0) {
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

    /**
     * Operator-configured trusted target binding controlling which leaf data adapters and endpoint
     * destinations may receive an upstream credential emitted by this identity plugin.
     */
    public record UpstreamCredentialTarget(
            String target,
            Set<String> adapterTypes,
            Set<String> allowedBaseUrls) {

        public UpstreamCredentialTarget {
            if (target == null || target.isBlank()) {
                throw new IllegalStateException("upstreamCredentialTargets[].target is required");
            }
            target = target.trim();
            adapterTypes = immutableSet(adapterTypes);
            if (adapterTypes.isEmpty()) {
                throw new IllegalStateException(
                        "upstreamCredentialTargets[" + target + "].adapterTypes must not be empty");
            }
            Set<String> rawUrls = immutableSet(allowedBaseUrls);
            if (rawUrls.isEmpty()) {
                throw new IllegalStateException(
                        "upstreamCredentialTargets[" + target + "].allowedBaseUrls must not be empty");
            }
            LinkedHashSet<String> normalizedUrls = new LinkedHashSet<>();
            for (String raw : rawUrls) {
                normalizedUrls.add(normalizeBaseUrl(raw, target));
            }
            allowedBaseUrls = Collections.unmodifiableSet(normalizedUrls);
        }

        public boolean matches(String requestedTarget, String adapterType, URI destination) {
            if (requestedTarget == null || !target.equals(requestedTarget.trim())) {
                return false;
            }
            if (adapterType == null || !adapterTypes.contains(adapterType.trim())) {
                return false;
            }
            return matchesDestination(destination);
        }

        private boolean matchesDestination(URI destination) {
            NormalizedEndpoint dest = normalizeEndpoint(destination);
            if (dest == null) {
                return false;
            }
            for (String allowedRaw : allowedBaseUrls) {
                NormalizedEndpoint allowed = normalizeEndpoint(URI.create(allowedRaw));
                if (allowed != null && dest.matchesBase(allowed)) {
                    return true;
                }
            }
            return false;
        }

        private static String normalizeBaseUrl(String raw, String target) {
            URI parsed;
            try {
                parsed = URI.create(raw);
            } catch (IllegalArgumentException e) {
                throw new IllegalStateException(
                        "Invalid allowedBaseUrl in upstreamCredentialTargets[" + target + "]: " + raw, e);
            }
            if (parsed.getRawQuery() != null || parsed.getRawFragment() != null) {
                throw new IllegalStateException(
                        "allowedBaseUrl in upstreamCredentialTargets[" + target + "] must not contain query or fragment: " + raw);
            }
            NormalizedEndpoint normalized = normalizeEndpoint(parsed);
            if (normalized == null) {
                throw new IllegalStateException(
                        "Invalid allowedBaseUrl in upstreamCredentialTargets[" + target + "]: " + raw);
            }
            return normalized.toCanonicalString();
        }

        private record NormalizedEndpoint(String scheme, String host, int port, String path) {
            boolean matchesBase(NormalizedEndpoint base) {
                if (!scheme.equals(base.scheme) || !host.equals(base.host) || port != base.port) {
                    return false;
                }
                return base.path.isEmpty() || path.equals(base.path) || path.startsWith(base.path + "/");
            }

            String toCanonicalString() {
                boolean defaultPort = ("http".equals(scheme) && port == 80) || ("https".equals(scheme) && port == 443);
                String authority = defaultPort ? host : host + ":" + port;
                return scheme + "://" + authority + path;
            }
        }

        private static NormalizedEndpoint normalizeEndpoint(URI uri) {
            if (uri == null || uri.getScheme() == null || uri.getHost() == null || uri.getRawUserInfo() != null) {
                return null;
            }
            String scheme = uri.getScheme().toLowerCase(Locale.ROOT);
            if (!"http".equals(scheme) && !"https".equals(scheme)) {
                return null;
            }
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            int port = uri.getPort();
            if (port == -1) {
                port = "https".equals(scheme) ? 443 : 80;
            } else if (port <= 0 || port > 65535) {
                return null;
            }
            String originalRawPath = uri.getRawPath();
            if (hasUnsafeRawPath(originalRawPath)) {
                return null;
            }
            URI normalizedUri = uri.normalize();
            String rawPath = normalizedUri.getRawPath();
            if (hasUnsafeRawPath(rawPath)) {
                return null;
            }
            String path = rawPath == null ? "" : rawPath.replaceAll("/+$", "");
            return new NormalizedEndpoint(scheme, host, port, path);
        }

        private static boolean hasUnsafeRawPath(String rawPath) {
            if (rawPath == null || rawPath.isEmpty()) {
                return false;
            }
            if (rawPath.contains("//") || rawPath.contains("\\") || rawPath.contains(";")) {
                return true;
            }
            String lower = rawPath.toLowerCase(Locale.ROOT);
            if (lower.contains("%2e") || lower.contains("%2f") || lower.contains("%5c")) {
                return true;
            }
            for (String segment : rawPath.split("/", -1)) {
                if (".".equals(segment) || "..".equals(segment)) {
                    return true;
                }
            }
            return false;
        }
    }

    private final String id;
    private final boolean enabled;
    private final int order;
    private final Set<Capability> allowedCapabilities;
    private final Timeouts timeouts;
    private final AuthPolicy authPolicy;
    private final DirectoryPolicy directoryPolicy;
    private final Map<String, Object> settings;
    private final List<UpstreamCredentialTarget> upstreamCredentialTargets;

    public IdentityPluginConfig(String id, boolean enabled, int order, Set<Capability> allowedCapabilities,
            Timeouts timeouts, AuthPolicy authPolicy, DirectoryPolicy directoryPolicy, Map<String, Object> settings) {
        this(id, enabled, order, allowedCapabilities, timeouts, authPolicy, directoryPolicy, settings, List.of());
    }

    public IdentityPluginConfig(String id, boolean enabled, int order, Set<Capability> allowedCapabilities,
            Timeouts timeouts, AuthPolicy authPolicy, DirectoryPolicy directoryPolicy, Map<String, Object> settings,
            List<UpstreamCredentialTarget> upstreamCredentialTargets) {
        if (id == null || !ID.matcher(id).matches()) {
            throw new IllegalStateException("Invalid identity plugin id: " + id);
        }
        if (enabled && allowedCapabilities.isEmpty()) {
            throw new IllegalStateException("Enabled identity plugin [" + id + "] must declare allowedCapabilities");
        }
        List<UpstreamCredentialTarget> targets = upstreamCredentialTargets == null
                ? List.of() : List.copyOf(upstreamCredentialTargets);
        LinkedHashSet<String> seenTargets = new LinkedHashSet<>();
        for (UpstreamCredentialTarget target : targets) {
            if (target == null) {
                throw new IllegalStateException("Identity plugin [" + id + "] upstreamCredentialTargets cannot contain null");
            }
            if (!seenTargets.add(target.target())) {
                throw new IllegalStateException(
                        "Identity plugin [" + id + "] declares duplicate upstreamCredentialTargets target: " + target.target());
            }
        }
        this.id = id;
        this.enabled = enabled;
        this.order = order;
        this.allowedCapabilities = Set.copyOf(allowedCapabilities);
        this.timeouts = timeouts;
        this.authPolicy = authPolicy;
        this.directoryPolicy = directoryPolicy;
        this.settings = Collections.unmodifiableMap(settings);
        this.upstreamCredentialTargets = targets;
    }

    public String id() { return id; }
    public boolean enabled() { return enabled; }
    public int order() { return order; }
    public Set<Capability> allowedCapabilities() { return allowedCapabilities; }
    public boolean allows(Capability capability) { return enabled && allowedCapabilities.contains(capability); }
    public Timeouts timeouts() { return timeouts; }
    public AuthPolicy authPolicy() { return authPolicy; }
    public DirectoryPolicy directoryPolicy() { return directoryPolicy; }
    public Map<String, Object> settings() { return settings; }
    public List<UpstreamCredentialTarget> upstreamCredentialTargets() { return upstreamCredentialTargets; }

    public boolean declaresUpstreamTarget(String target) {
        if (target == null || target.isBlank()) {
            return false;
        }
        String trimmed = target.trim();
        return upstreamCredentialTargets.stream().anyMatch(binding -> binding.target().equals(trimmed));
    }

    public boolean allowsUpstreamTarget(String target, String adapterType, URI destination) {
        return upstreamCredentialTargets.stream().anyMatch(binding -> binding.matches(target, adapterType, destination));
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
}
