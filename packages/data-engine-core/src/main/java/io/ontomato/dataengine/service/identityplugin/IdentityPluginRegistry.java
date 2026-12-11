package io.ontomato.dataengine.service.identityplugin;

import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.DIRECTORY;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.PASSWORD;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.REDIRECT;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;

import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.identity.spi.DirectorySnapshot;
import io.ontomato.dataengine.identity.spi.IdentityPlugin;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.BeginRequest;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.BeginResult;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.CompleteRequest;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.Description;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.RedirectIdentity;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.VerifiedExternalIdentity;
import io.ontomato.dataengine.identity.spi.IdentityPluginApi;
import io.ontomato.dataengine.plugins.ExternalJarLoader;
import io.ontomato.dataengine.plugins.ExternalJarLoader.PluginDirectory;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRuntime.Handlers;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.PublicProvidersView;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.PublicRedirectProvider;
import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;

/** Joins deployment configuration to startup results and owns plugin lifecycles. */
@Slf4j
@Component
public class IdentityPluginRegistry implements AutoCloseable {
    public static final String ENV_CONFIG_PATH = "ONTOMATO_IDENTITY_PLUGINS_CONFIG";
    public static final String REDIRECT_PATH = "/sso/identity-plugins";
    private static final Pattern PLACEHOLDER = Pattern.compile("\\$\\{([A-Z_][A-Z0-9_]*)}");
    private static final ObjectMapper MAPPER = new ObjectMapper();

    public enum LoadStatus { READY, DISABLED, UNCONFIGURED, INCOMPATIBLE, FAILED, MISSING }

    public record PluginState(String id, IdentityPluginConfig config, LoadStatus status, String jarName,
            String declaredApiVersion, int expectedApiVersion, String reason, Description description,
            Set<Capability> effectiveCapabilities) {}

    private record Loaded(IdentityPluginRuntime runtime, Handlers handlers, IdentityPluginConfig config) {}

    private final Map<String, PluginState> states = new TreeMap<>();
    private final Map<String, Loaded> loaded = new LinkedHashMap<>();
    private final String publicBasePath;
    private final IdentityPluginConfig passwordPlugin;

    @Autowired
    public IdentityPluginRegistry(Environment environment) {
        this(readConfig(environment), Path.of("identity-plugins"),
                environment.getProperty("PUBLIC_BASE_PATH", ""));
    }

    public IdentityPluginRegistry(List<IdentityPluginConfig> configs, Path root, String publicBasePath) {
                String prefix = publicBasePath.strip().replaceAll("/+$", "");
        this.publicBasePath = prefix.isEmpty() || prefix.startsWith("/") ? prefix : "/" + prefix;
        Map<String, IdentityPluginConfig> byId = configs.stream()
                .collect(Collectors.toMap(IdentityPluginConfig::id, config -> config));
        var passwords = configs.stream().filter(config -> config.allows(PASSWORD)).map(IdentityPluginConfig::id).toList();
        if (passwords.size() > 1) {
            throw new IllegalStateException("Only one password identity plugin can be enabled: " + passwords);
        }
        var contract = new ExternalJarLoader.Contract("identity", IdentityPluginApi.VERSION,
                IdentityPluginApi.MANIFEST_HEADER, IdentityPlugin.class);
        var discovery = ExternalJarLoader.discover(root, contract, IdentityPlugin.class.getClassLoader(),
                IdentityPlugin.class.getPackageName()::equals);
        for (var problem : discovery.skipped()) {
            LoadStatus status = problem.reason().startsWith("Incompatible")
                    ? LoadStatus.INCOMPATIBLE : LoadStatus.FAILED;
            states.put(problem.pluginDir(), new PluginState(problem.pluginDir(), byId.get(problem.pluginDir()),
                    status, problem.jarName(), problem.declaredApiVersion(), problem.expectedApiVersion(),
                    problem.reason(), null, Set.of()));
        }
        for (var directory : discovery.directories()) {
            load(directory, byId.get(directory.id()));
        }
        for (var config : configs) {
            if (!states.containsKey(config.id())) {
                String reason = "No identity plugin JAR found in " + root.resolve(config.id());
                log.warn("Identity plugin [{}]: {}", config.id(), reason);
                states.put(config.id(), state(config.id(), config, LoadStatus.MISSING, null, null, reason));
            }
        }
        passwordPlugin = loaded.values().stream().map(Loaded::config)
                .filter(config -> states.get(config.id()).effectiveCapabilities().contains(PASSWORD))
                .findFirst().orElse(null);
    }

    private void load(PluginDirectory directory, IdentityPluginConfig config) {
        String id = directory.id();
        String version = Integer.toString(IdentityPluginApi.VERSION);
        if (config == null || !config.enabled()) {
            states.put(id, state(id, config, config == null ? LoadStatus.UNCONFIGURED : LoadStatus.DISABLED,
                    directory.jarName(), version, null));
            ExternalJarLoader.close(directory.loader());
            return;
        }
        var runtime = new IdentityPluginRuntime(directory);
        try {
            Handlers handlers = runtime.initialize(config);
            Set<Capability> effective = handlers.capabilities();
            effective.retainAll(config.allowedCapabilities());
            loaded.put(id, new Loaded(runtime, handlers, config));
            states.put(id, new PluginState(id, config, LoadStatus.READY, directory.jarName(), version,
                    IdentityPluginApi.VERSION, null, handlers.description(), Set.copyOf(effective)));
            log.info("Loaded identity plugin [{}] from {} (API {})", id, directory.jarName(), version);
        } catch (IdentityPluginException e) {
            runtime.discard();
            states.put(id, state(id, config, LoadStatus.FAILED, directory.jarName(), version, e.operatorReason()));
            log.error("Cannot load identity plugin [{}] from {} (API {}): {}",
                    id, directory.jarName(), version, e.operatorReason());
        }
    }

    private static PluginState state(String id, IdentityPluginConfig config, LoadStatus status, String jar,
            String declaredVersion, String reason) {
        return new PluginState(id, config, status, jar, declaredVersion, IdentityPluginApi.VERSION,
                reason, null, Set.of());
    }

    public static IdentityPluginRegistry empty() {
        return new IdentityPluginRegistry(List.of(), Path.of("identity-plugins"), "");
    }

    public Optional<IdentityPluginConfig> passwordPlugin() { return Optional.ofNullable(passwordPlugin); }

    public Optional<IdentityPluginConfig> find(String id) {
        return Optional.ofNullable(states.get(id)).map(PluginState::config);
    }

    public boolean contains(String id) { return states.containsKey(id); }

    public List<PluginState> all() {
        return states.values().stream().sorted(Comparator.comparingInt(
                state -> state.config() == null ? 0 : state.config().order())).toList();
    }

    public List<IdentityPluginConfig> directoryPlugins() {
        return all().stream().filter(state -> state.effectiveCapabilities().contains(DIRECTORY))
                .map(PluginState::config).toList();
    }

    public String publicBasePath() { return publicBasePath; }

    public PublicProvidersView publicProviders() {
        List<PublicRedirectProvider> providers = all().stream()
                .filter(state -> state.effectiveCapabilities().contains(REDIRECT))
                .map(state -> new PublicRedirectProvider(state.id(), state.description().displayName(),
                        state.description().buttonLabel(), state.description().icon(),
                        publicBasePath + "/api/data-query" + REDIRECT_PATH + "/" + state.id() + "/login", true))
                .toList();
        return new PublicProvidersView(passwordPlugin != null, providers);
    }

    public Optional<VerifiedExternalIdentity> verifyPassword(String id, String loginCode, String password) {
        Loaded plugin = require(id, PASSWORD);
        return plugin.runtime().call("verifyPassword", plugin.config().timeouts().passwordMs(),
                () -> plugin.handlers().password().orElseThrow().verifyPassword(loginCode, password));
    }

    public BeginResult beginLogin(String id, BeginRequest request) {
        Loaded plugin = require(id, REDIRECT);
        return plugin.runtime().call("beginLogin", plugin.config().timeouts().beginLoginMs(),
                () -> plugin.handlers().redirect().orElseThrow().beginLogin(request));
    }

    public Optional<RedirectIdentity> completeLogin(String id, CompleteRequest request) {
        Loaded plugin = require(id, REDIRECT);
        return plugin.runtime().call("completeLogin", plugin.config().timeouts().completeLoginMs(),
                () -> plugin.handlers().redirect().orElseThrow().completeLogin(request));
    }

    public DirectorySnapshot readDirectory(String id, Set<String> domains) {
        Loaded plugin = require(id, DIRECTORY);
        return plugin.runtime().call("readDirectory", plugin.config().timeouts().directoryMs(),
                () -> plugin.handlers().directory().orElseThrow().readDirectory(domains));
    }

    private Loaded require(String id, Capability capability) {
        PluginState state = states.get(id);
        if (state == null) {
            throw new IdentityPluginException(404, "PLUGIN_NOT_FOUND",
                    GovernanceRefusals.currentCopy().get("auth.error.pluginNotFound"),
                    "Identity plugin not found: " + id);
        }
        if (!state.effectiveCapabilities().contains(capability)) {
            throw new IdentityPluginException(403, "CAPABILITY_DISABLED",
                    GovernanceRefusals.currentCopy().get("auth.error.pluginCapabilityDisabled"),
                    "Identity plugin [" + id + "] has no enabled " + capability.wireName() + " handler");
        }
        return loaded.get(id);
    }

    @Override
    @PreDestroy
    public void close() {
        for (var plugin : loaded.values()) {
            plugin.runtime().close(plugin.handlers(), plugin.config().timeouts().createMs());
        }
    }

    private static List<IdentityPluginConfig> readConfig(Environment environment) {
        String path = environment.getProperty(ENV_CONFIG_PATH);
        if (path == null || path.isBlank()) {
            return List.of();
        }
        try {
            return parseDocument(Files.readString(Path.of(path)), environment);
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot read identity plugin config " + path, e);
        }
    }

    static List<IdentityPluginConfig> parseDocument(String text, Environment environment) {
        Object yaml = new Yaml(new SafeConstructor(new LoaderOptions())).load(text);
        if (yaml == null) {
            return List.of();
        }
        RawDocument document = MAPPER.convertValue(expand(yaml, environment), RawDocument.class);
        List<IdentityPluginConfig> configs = new ArrayList<>();
        for (RawPlugin plugin : document.plugins()) {
            Set<Capability> capabilities = plugin.allowedCapabilities() == null ? Set.of()
                    : plugin.allowedCapabilities().stream().map(value -> Capability.valueOf(value.toUpperCase(Locale.ROOT)))
                            .collect(Collectors.toSet());
            configs.add(new IdentityPluginConfig(plugin.id(), plugin.enabled() == null || plugin.enabled(),
                    plugin.order(), capabilities, toTimeouts(plugin.timeoutsMs()),
                    plugin.authPolicy() == null ? AuthPolicy.defaults() : plugin.authPolicy(),
                    plugin.directoryPolicy() == null ? DirectoryPolicy.defaults() : plugin.directoryPolicy(),
                    plugin.settings() == null ? Map.of() : plugin.settings()));
        }
        return List.copyOf(configs);
    }

    private static Timeouts toTimeouts(RawTimeouts raw) {
        Timeouts defaults = Timeouts.defaults();
        if (raw == null) {
            return defaults;
        }
        return new Timeouts(raw.create() == null ? defaults.createMs() : raw.create(),
                raw.password() == null ? defaults.passwordMs() : raw.password(),
                raw.beginLogin() == null ? defaults.beginLoginMs() : raw.beginLogin(),
                raw.completeLogin() == null ? defaults.completeLoginMs() : raw.completeLogin(),
                raw.directory() == null ? defaults.directoryMs() : raw.directory());
    }

    private static Object expand(Object value, Environment environment) {
        if (value instanceof Map<?, ?> entries) {
            Map<Object, Object> result = new LinkedHashMap<>();
            entries.forEach((key, item) -> result.put(key, expand(item, environment)));
            return result;
        }
        if (value instanceof List<?> items) {
            return items.stream().map(item -> expand(item, environment)).toList();
        }
        if (value instanceof String text) {
            return PLACEHOLDER.matcher(text).replaceAll(match -> {
                String key = match.group(1);
                String resolved = environment.getProperty(key);
                if (resolved == null || resolved.isBlank()) {
                    throw new IllegalStateException("Missing environment variable in identity plugin config: " + key);
                }
                return Matcher.quoteReplacement(resolved);
            });
        }
        return value;
    }

    private record RawDocument(List<RawPlugin> plugins) {}

    private record RawPlugin(String id, Boolean enabled, int order, List<String> allowedCapabilities,
            RawTimeouts timeoutsMs, AuthPolicy authPolicy, DirectoryPolicy directoryPolicy,
            Map<String, Object> settings) {}

    private record RawTimeouts(Integer create, Integer password, Integer beginLogin, Integer completeLogin,
            Integer directory) {}
}
