package io.ontomato.dataengine.service.identityplugin;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import lombok.extern.slf4j.Slf4j;

/**
 * 身份插件登记中心：启动期从部署配置加载并强校验全部插件定义（含 v1 最多 1 个启用账密插件约束）。
 */
@Slf4j
@Component
public class IdentityPluginRegistry {

    public static final String ENV_CONFIG_PATH = "ONTOMATO_IDENTITY_PLUGINS_CONFIG";
    public static final String ENV_INLINE_CONFIG = "ONTOMATO_IDENTITY_PLUGINS";
    public static final String ENV_PUBLIC_BASE_PATH = "PUBLIC_BASE_PATH";

    private static final Pattern PLACEHOLDER = Pattern.compile("\\$\\{([A-Za-z_][A-Za-z0-9_]*)}");
    private static final ObjectMapper MAPPER = new ObjectMapper()
            .configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false);

    private final Map<String, IdentityPluginConfig> pluginsById;
    private final List<IdentityPluginConfig> orderedEnabled;
    private final IdentityPluginConfig passwordPlugin;
    private final String publicBasePath;

    @Autowired
    public IdentityPluginRegistry(Environment environment) {
        this(loadFromEnvironment(environment), normalizeBasePath(environment.getProperty(ENV_PUBLIC_BASE_PATH, "")));
    }

    public IdentityPluginRegistry(List<IdentityPluginConfig> plugins, String publicBasePath) {
        this.publicBasePath = normalizeBasePath(publicBasePath);
        Map<String, IdentityPluginConfig> map = new LinkedHashMap<>();
        List<IdentityPluginConfig> enabled = new ArrayList<>();
        IdentityPluginConfig foundPassword = null;
        for (IdentityPluginConfig plugin : plugins == null ? List.<IdentityPluginConfig>of() : plugins) {
            if (map.put(plugin.id(), plugin) != null) {
                throw new IllegalStateException("Duplicate identity plugin id: " + plugin.id());
            }
            if (plugin.enabled()) {
                enabled.add(plugin);
                if (plugin.allows(Capability.PASSWORD)) {
                    if (foundPassword != null) {
                        throw new IllegalStateException("At most one enabled password identity plugin is allowed in v1; found ["
                                + foundPassword.id() + "] and [" + plugin.id() + "]");
                    }
                    foundPassword = plugin;
                }
            }
        }
        enabled.sort(Comparator.comparingInt(IdentityPluginConfig::order).thenComparing(IdentityPluginConfig::id));
        this.pluginsById = Map.copyOf(map);
        this.orderedEnabled = List.copyOf(enabled);
        this.passwordPlugin = foundPassword;
        if (!this.pluginsById.isEmpty()) {
            log.info("Loaded {} identity plugin(s) ({} enabled)", this.pluginsById.size(), this.orderedEnabled.size());
        }
    }

    public static IdentityPluginRegistry empty() {
        return new IdentityPluginRegistry(List.of(), "");
    }

    public Optional<IdentityPluginConfig> find(String pluginId) {
        if (pluginId == null || pluginId.isBlank()) {
            return Optional.empty();
        }
        return Optional.ofNullable(pluginsById.get(pluginId));
    }

    public List<IdentityPluginConfig> all() {
        return List.copyOf(pluginsById.values());
    }

    public List<IdentityPluginConfig> enabled() {
        return orderedEnabled;
    }

    public Optional<IdentityPluginConfig> passwordPlugin() {
        return Optional.ofNullable(passwordPlugin);
    }

    public String publicBasePath() {
        return publicBasePath;
    }

    public static List<IdentityPluginConfig> parseDocument(String rawYamlOrJson, Environment environment) {
        if (rawYamlOrJson == null || rawYamlOrJson.isBlank()) {
            return List.of();
        }
        String resolved = resolvePlaceholders(rawYamlOrJson, environment);
        Yaml yaml = new Yaml(new SafeConstructor(new LoaderOptions()));
        Object loaded = yaml.load(resolved);
        if (loaded == null) {
            return List.of();
        }
        RawConfigDoc doc = MAPPER.convertValue(loaded, RawConfigDoc.class);
        if (doc == null || doc.plugins == null) {
            return List.of();
        }
        List<IdentityPluginConfig> list = new ArrayList<>();
        for (RawPlugin raw : doc.plugins) {
            if (raw == null) {
                throw new IllegalStateException("Identity plugin entry must not be null");
            }
            boolean enabled = raw.enabled == null || raw.enabled;
            int order = raw.order == null ? 0 : raw.order;
            Set<Capability> caps = new LinkedHashSet<>();
            if (raw.allowedCapabilities != null) {
                for (String cap : raw.allowedCapabilities) {
                    caps.add(Capability.fromWire(cap));
                }
            }
            Timeouts timeouts = raw.timeoutsMs == null ? Timeouts.defaults() : new Timeouts(
                    raw.timeoutsMs.manifest == null ? IdentityPluginConfig.DEFAULT_MANIFEST_TIMEOUT_MS : raw.timeoutsMs.manifest,
                    raw.timeoutsMs.password == null ? IdentityPluginConfig.DEFAULT_PASSWORD_TIMEOUT_MS : raw.timeoutsMs.password,
                    raw.timeoutsMs.directory == null ? IdentityPluginConfig.DEFAULT_DIRECTORY_TIMEOUT_MS : raw.timeoutsMs.directory);
            AuthPolicy authPolicy = raw.authPolicy == null ? AuthPolicy.defaults() : new AuthPolicy(
                    Boolean.TRUE.equals(raw.authPolicy.autoProvision),
                    IdentityPluginConfig.toStringSet(raw.authPolicy.provisionDomainIds),
                    IdentityPluginConfig.toStringSet(raw.authPolicy.provisionRoleNames),
                    IdentityPluginConfig.toStringSet(raw.authPolicy.allowedDomains));
            DirectoryPolicy dirPolicy = raw.directoryPolicy == null ? DirectoryPolicy.defaults() : new DirectoryPolicy(
                    raw.directoryPolicy.cron,
                    IdentityPluginConfig.toStringSet(raw.directoryPolicy.targetDomainIds),
                    Boolean.TRUE.equals(raw.directoryPolicy.allowGlobalAccountDelete),
                    Boolean.TRUE.equals(raw.directoryPolicy.allowDomainMembershipRevoke));
            list.add(new IdentityPluginConfig(
                    raw.id, enabled, raw.baseUrl, raw.sharedSecret, order, caps, timeouts, authPolicy, dirPolicy));
        }
        return list;
    }

    private static List<IdentityPluginConfig> loadFromEnvironment(Environment environment) {
        String path = environment.getProperty(ENV_CONFIG_PATH);
        String inline = environment.getProperty(ENV_INLINE_CONFIG);
        if (path != null && !path.isBlank()) {
            Path configPath = Path.of(path.trim());
            if (!Files.isRegularFile(configPath)) {
                throw new IllegalStateException("Identity plugin config file not found: " + configPath);
            }
            try {
                String content = Files.readString(configPath, StandardCharsets.UTF_8);
                return parseDocument(content, environment);
            } catch (IOException e) {
                throw new IllegalStateException("Failed to read identity plugin config file: " + configPath, e);
            }
        }
        if (inline != null && !inline.isBlank()) {
            return parseDocument(inline, environment);
        }
        return List.of();
    }

    private static String resolvePlaceholders(String text, Environment environment) {
        Matcher matcher = PLACEHOLDER.matcher(text);
        StringBuilder out = new StringBuilder();
        while (matcher.find()) {
            String key = matcher.group(1);
            String value = environment == null ? System.getenv(key) : environment.getProperty(key);
            if (value == null || value.isBlank()) {
                throw new IllegalStateException("Missing environment variable referenced by identity plugin config: " + key);
            }
            matcher.appendReplacement(out, Matcher.quoteReplacement(value));
        }
        matcher.appendTail(out);
        return out.toString();
    }

    static String normalizeBasePath(String raw) {
        if (raw == null || raw.isBlank()) {
            return "";
        }
        String trimmed = raw.trim();
        while (trimmed.endsWith("/")) {
            trimmed = trimmed.substring(0, trimmed.length() - 1);
        }
        if (trimmed.isEmpty()) {
            return "";
        }
        return trimmed.startsWith("/") ? trimmed : "/" + trimmed;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private static final class RawConfigDoc {
        public List<RawPlugin> plugins;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private static final class RawPlugin {
        public String id;
        public Boolean enabled;
        public String baseUrl;
        public String sharedSecret;
        public Integer order;
        public List<String> allowedCapabilities;
        public RawTimeouts timeoutsMs;
        public RawAuthPolicy authPolicy;
        public RawDirectoryPolicy directoryPolicy;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private static final class RawTimeouts {
        public Integer manifest;
        public Integer password;
        public Integer directory;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private static final class RawAuthPolicy {
        public Boolean autoProvision;
        public List<String> provisionDomainIds;
        public List<String> provisionRoleNames;
        public List<String> allowedDomains;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private static final class RawDirectoryPolicy {
        public String cron;
        public List<String> targetDomainIds;
        public Boolean allowGlobalAccountDelete;
        public Boolean allowDomainMembershipRevoke;
    }
}
