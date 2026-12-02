package io.ontomato.dataengine.service.identityplugin;

import java.util.Collections;
import java.util.LinkedHashSet;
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

    private final String id;
    private final boolean enabled;
    private final int order;
    private final Set<Capability> allowedCapabilities;
    private final Timeouts timeouts;
    private final AuthPolicy authPolicy;
    private final DirectoryPolicy directoryPolicy;
    private final Map<String, Object> settings;

    public IdentityPluginConfig(String id, boolean enabled, int order, Set<Capability> allowedCapabilities,
            Timeouts timeouts, AuthPolicy authPolicy, DirectoryPolicy directoryPolicy, Map<String, Object> settings) {
        if (id == null || !ID.matcher(id).matches()) {
            throw new IllegalStateException("Invalid identity plugin id: " + id);
        }
        if (enabled && allowedCapabilities.isEmpty()) {
            throw new IllegalStateException("Enabled identity plugin [" + id + "] must declare allowedCapabilities");
        }
        this.id = id;
        this.enabled = enabled;
        this.order = order;
        this.allowedCapabilities = Set.copyOf(allowedCapabilities);
        this.timeouts = timeouts;
        this.authPolicy = authPolicy;
        this.directoryPolicy = directoryPolicy;
        this.settings = Collections.unmodifiableMap(settings);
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
