package io.ontomato.dataengine.service.identityplugin;

import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.DIRECTORY;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.PASSWORD;
import static io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability.REDIRECT;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.core.env.StandardEnvironment;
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
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.DiskSnapshot;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.ManifestMetadata;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.StartupSnapshot;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.UpstreamCredentialTarget;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRuntime.Handlers;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.PublicProvidersView;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.PublicRedirectProvider;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;

/** Joins deployment configuration to startup results and owns plugin lifecycles. */
@Slf4j
@Component
public class IdentityPluginRegistry implements AutoCloseable {
    public static final String ENV_CONFIG_PATH = "ONTOMATO_IDENTITY_PLUGINS_CONFIG";
    public static final String ENV_PLUGINS_DIR = "ONTOMATO_IDENTITY_PLUGINS_DIR";
    public static final String PROPERTY_PLUGINS_DIR = "ontomato.identity-plugins.dir";
    public static final String DEFAULT_PLUGINS_DIR = "identity-plugins";
    public static final String REDIRECT_PATH = "/sso/identity-plugins";
    public static final ExternalJarLoader.Contract CONTRACT = new ExternalJarLoader.Contract(
            "identity", IdentityPluginApi.VERSION, IdentityPluginApi.MANIFEST_HEADER, IdentityPlugin.class);
    private static final Pattern PLACEHOLDER = Pattern.compile("\\$\\{([A-Z_][A-Z0-9_]*)}");
    private static final ObjectMapper MAPPER = new ObjectMapper();

    public enum LoadStatus { READY, DISABLED, UNCONFIGURED, INCOMPATIBLE, FAILED, MISSING }

    public record PluginState(String id, IdentityPluginConfig config, LoadStatus status, String jarName,
            String declaredApiVersion, int expectedApiVersion, String reason, Description description,
            Set<Capability> effectiveCapabilities) {}

    /**
     * Non-secret projection of a live {@code identity-plugins.yaml} entry parsed with the same
     * environment-placeholder expansion semantics as startup loading.
     */
    record ConfiguredPluginSummary(
            String id,
            boolean enabled,
            Set<Capability> allowedCapabilities,
            String directoryCron,
            Set<String> targetDomainIds) {}

    private record Loaded(IdentityPluginRuntime runtime, Handlers handlers, IdentityPluginConfig config) {}

    private record StartupDiskMeta(String checksum, ManifestMetadata manifest, String implVersion) {}

    private final Map<String, PluginState> states = new TreeMap<>();
    private final Map<String, StartupSnapshot> startupSnapshots = new TreeMap<>();
    private final Map<String, Loaded> loaded = new LinkedHashMap<>();
    private final Path pluginsRoot;
    private final Path configFile;
    private final Environment environment;
    private final String publicBasePath;
    private final IdentityPluginConfig passwordPlugin;

    @Autowired
    public IdentityPluginRegistry(Environment environment) {
        this(readConfig(environment), resolvePluginsDir(environment), resolveConfigFile(environment),
                environment, environment.getProperty("PUBLIC_BASE_PATH", ""));
    }

    public IdentityPluginRegistry(List<IdentityPluginConfig> configs, Path root, String publicBasePath) {
        this(configs, root, null, new StandardEnvironment(), publicBasePath);
    }

    public IdentityPluginRegistry(List<IdentityPluginConfig> configs, Path root, Path configFile, String publicBasePath) {
        this(configs, root, configFile, new StandardEnvironment(), publicBasePath);
    }

    public IdentityPluginRegistry(
            List<IdentityPluginConfig> configs,
            Path root,
            Path configFile,
            Environment environment,
            String publicBasePath) {
        this.pluginsRoot = root == null ? Path.of(DEFAULT_PLUGINS_DIR) : root;
        this.configFile = configFile;
        this.environment = environment == null ? new StandardEnvironment() : environment;
        String prefix = publicBasePath.strip().replaceAll("/+$", "");
        this.publicBasePath = prefix.isEmpty() || prefix.startsWith("/") ? prefix : "/" + prefix;
        Map<String, IdentityPluginConfig> byId = configs.stream()
                .collect(Collectors.toMap(IdentityPluginConfig::id, config -> config));
        var passwords = configs.stream().filter(config -> config.allows(PASSWORD)).map(IdentityPluginConfig::id).toList();
        if (passwords.size() > 1) {
            throw new IllegalStateException("Only one password identity plugin can be enabled: " + passwords);
        }
        Map<String, StartupDiskMeta> startupDisk = snapshotStartupDirectories(this.pluginsRoot);
        var discovery = ExternalJarLoader.discover(this.pluginsRoot, CONTRACT, IdentityPlugin.class.getClassLoader(),
                IdentityPlugin.class.getPackageName()::equals);
        for (var problem : discovery.skipped()) {
            LoadStatus status = problem.reason().startsWith("Incompatible")
                    ? LoadStatus.INCOMPATIBLE : LoadStatus.FAILED;
            states.put(problem.pluginDir(), new PluginState(problem.pluginDir(), byId.get(problem.pluginDir()),
                    status, problem.jarName(), problem.declaredApiVersion(), problem.expectedApiVersion(),
                    problem.reason(), null, Set.of()));
            StartupDiskMeta meta = startupDisk.get(problem.pluginDir());
            ManifestMetadata manifest = meta == null ? null : meta.manifest();
            startupSnapshots.put(problem.pluginDir(), new StartupSnapshot(
                    problem.pluginDir(), true, "failed", status.name(),
                    null, null, null,
                    manifest == null ? null : manifest.id(),
                    MarketPluginDirectory.firstNonBlank(
                            manifest == null ? null : manifest.version(),
                            meta == null ? null : meta.implVersion()),
                    meta == null ? null : meta.checksum(),
                    problem.jarName(), problem.declaredApiVersion(), problem.expectedApiVersion(),
                    problem.reason(), List.of(), null));
        }
        for (var directory : discovery.directories()) {
            load(directory, byId.get(directory.id()), startupDisk.get(directory.id()));
        }
        for (var entry : startupDisk.entrySet()) {
            String dirId = entry.getKey();
            if (!startupSnapshots.containsKey(dirId)) {
                var inspection = ExternalJarLoader.inspectDirectoryReadOnly(this.pluginsRoot.resolve(dirId), CONTRACT);
                ManifestMetadata manifest = entry.getValue().manifest();
                startupSnapshots.put(dirId, new StartupSnapshot(
                        dirId, true, "failed", LoadStatus.FAILED.name(),
                        null, null, null,
                        manifest == null ? null : manifest.id(),
                        MarketPluginDirectory.firstNonBlank(
                                manifest == null ? null : manifest.version(),
                                inspection.implementationVersion()),
                        entry.getValue().checksum(),
                        inspection.jarName(), inspection.declaredApiVersion(), inspection.expectedApiVersion(),
                        inspection.problem() == null ? "No identity plugin provider declared in directory" : inspection.problem(),
                        List.of(), null));
            }
        }
        for (var config : configs) {
            if (!states.containsKey(config.id())) {
                String reason = "No identity plugin JAR found in " + this.pluginsRoot.resolve(config.id());
                log.warn("Identity plugin [{}]: {}", config.id(), reason);
                states.put(config.id(), state(config.id(), config, LoadStatus.MISSING, null, null, reason));
                if (!startupSnapshots.containsKey(config.id())) {
                    startupSnapshots.put(config.id(), new StartupSnapshot(
                            config.id(), false, "not_found", LoadStatus.MISSING.name(),
                            null, null, null,
                            null, null, null,
                            null, null, IdentityPluginApi.VERSION,
                            reason, List.of(), null));
                }
            }
        }
        passwordPlugin = loaded.values().stream().map(Loaded::config)
                .filter(config -> states.get(config.id()).effectiveCapabilities().contains(PASSWORD))
                .findFirst().orElse(null);
    }

    private static Map<String, StartupDiskMeta> snapshotStartupDirectories(Path root) {
        Map<String, StartupDiskMeta> result = new TreeMap<>();
        List<Path> subdirectories;
        try {
            subdirectories = MarketPluginDirectory.listPluginSubdirectories(root);
        } catch (UncheckedIOException e) {
            log.warn("Cannot snapshot identity plugin root [{}]: {}", root, e.getMessage());
            return result;
        }
        for (Path sub : subdirectories) {
            String id = sub.getFileName().toString();
            String checksum = null;
            try {
                checksum = MarketPluginDirectory.computePayloadChecksum(sub);
            } catch (IOException e) {
                log.warn("Cannot compute startup checksum for identity plugin directory [{}]: {}", id, e.getMessage());
            }
            ManifestMetadata manifest = MarketPluginDirectory.readMarketManifest(sub, MarketPluginDirectory.marketKindFor(CONTRACT)).orElse(null);
            String implVersion = null;
            if (!Files.isSymbolicLink(sub)) {
                var inspection = ExternalJarLoader.inspectDirectoryReadOnly(sub, CONTRACT);
                implVersion = inspection.implementationVersion();
            }
            result.put(id, new StartupDiskMeta(checksum, manifest, implVersion));
        }
        return result;
    }

    private void load(PluginDirectory directory, IdentityPluginConfig config, StartupDiskMeta diskMeta) {
        String id = directory.id();
        String version = Integer.toString(IdentityPluginApi.VERSION);
        String startupChecksum = diskMeta == null ? null : diskMeta.checksum();
        ManifestMetadata manifest = diskMeta == null ? null : diskMeta.manifest();
        String startupMarketId = manifest == null ? null : manifest.id();
        String startupVersion = MarketPluginDirectory.firstNonBlank(
                manifest == null ? null : manifest.version(),
                directory.implementationVersion());
        if (config == null || !config.enabled()) {
            LoadStatus status = config == null ? LoadStatus.UNCONFIGURED : LoadStatus.DISABLED;
            states.put(id, state(id, config, status, directory.jarName(), version, null));
            startupSnapshots.put(id, new StartupSnapshot(
                    id, true, "unconfigured", status.name(),
                    null, null, null,
                    startupMarketId, startupVersion, startupChecksum,
                    directory.jarName(), version, IdentityPluginApi.VERSION,
                    status == LoadStatus.DISABLED ? "Disabled in identity-plugins.yaml" : null,
                    List.of(), null));
            ExternalJarLoader.close(directory.loader());
            return;
        }
        var runtime = new IdentityPluginRuntime(directory);
        try {
            Handlers handlers = runtime.initialize(config);
            Set<Capability> effective = handlers.capabilities();
            effective.retainAll(config.allowedCapabilities());
            List<String> capabilityNames = effective.stream().map(Capability::wireName).sorted().toList();
            loaded.put(id, new Loaded(runtime, handlers, config));
            states.put(id, new PluginState(id, config, LoadStatus.READY, directory.jarName(), version,
                    IdentityPluginApi.VERSION, null, handlers.description(), Set.copyOf(effective)));
            String loadedVersion = MarketPluginDirectory.firstNonBlank(
                    manifest == null ? null : manifest.version(),
                    handlers.description() == null ? null : handlers.description().pluginVersion(),
                    directory.implementationVersion());
            startupSnapshots.put(id, new StartupSnapshot(
                    id, true, "loaded", LoadStatus.READY.name(),
                    startupMarketId,
                    loadedVersion,
                    startupChecksum,
                    startupMarketId,
                    startupVersion,
                    startupChecksum,
                    directory.jarName(), version, IdentityPluginApi.VERSION,
                    null, capabilityNames, null));
            log.info("Loaded identity plugin [{}] from {} (API {})", id, directory.jarName(), version);
        } catch (IdentityPluginException e) {
            runtime.discard();
            states.put(id, state(id, config, LoadStatus.FAILED, directory.jarName(), version, e.operatorReason()));
            startupSnapshots.put(id, new StartupSnapshot(
                    id, true, "failed", LoadStatus.FAILED.name(),
                    null, null, null,
                    startupMarketId, startupVersion, startupChecksum,
                    directory.jarName(), version, IdentityPluginApi.VERSION,
                    e.operatorReason(), List.of(), null));
            log.error("Cannot load identity plugin [{}] from {} (API {}): {}",
                    id, directory.jarName(), version, e.operatorReason());
        }
    }

    public Path pluginsRoot() { return pluginsRoot; }

    public Path configFile() { return configFile; }

    /**
     * Reads the live {@code identity-plugins.yaml} entry for {@code pluginId} using the same YAML
     * parsing and {@code ${ENV_VAR}} placeholder expansion as startup loading, projecting only
     * non-secret activation metadata (ID, enabled state, capabilities, and directory sync policy).
     */
    Optional<ConfiguredPluginSummary> readLiveConfiguredSummary(String pluginId) throws IOException {
        if (configFile == null) {
            return find(pluginId).map(config -> new ConfiguredPluginSummary(
                    config.id(),
                    config.enabled(),
                    Set.copyOf(config.allowedCapabilities()),
                    config.directoryPolicy() == null ? "-" : config.directoryPolicy().cron(),
                    config.directoryPolicy() == null ? Set.of() : Set.copyOf(config.directoryPolicy().targetDomainIds())));
        }
        if (Files.notExists(configFile, LinkOption.NOFOLLOW_LINKS)) {
            return Optional.empty();
        }
        String rawText = Files.readString(configFile);
        return parseLiveSummary(rawText, environment, pluginId);
    }

    static Optional<ConfiguredPluginSummary> parseLiveSummary(String text, Environment env, String pluginId) {
        Object yaml = new Yaml(new SafeConstructor(new LoaderOptions())).load(text);
        if (yaml == null) {
            return Optional.empty();
        }
        if (!(yaml instanceof Map<?, ?> doc)) {
            throw new IllegalArgumentException("Identity plugin config root must be a YAML mapping");
        }
        Object pluginsObj = doc.get("plugins");
        if (pluginsObj == null) {
            return Optional.empty();
        }
        if (!(pluginsObj instanceof List<?> plugins)) {
            throw new IllegalArgumentException("Identity plugin config 'plugins' must be a list");
        }
        for (Object item : plugins) {
            if (!(item instanceof Map<?, ?> rawMap)) {
                throw new IllegalArgumentException("Each identity plugin entry must be a YAML mapping");
            }
            // Project only non-secret control fields before expanding placeholders so settings secrets
            // are never read into preflight memory while ID/enabled/capabilities/sync match startup semantics.
            Map<String, Object> projection = new LinkedHashMap<>();
            if (rawMap.containsKey("id")) projection.put("id", rawMap.get("id"));
            if (rawMap.containsKey("enabled")) projection.put("enabled", rawMap.get("enabled"));
            if (rawMap.containsKey("allowedCapabilities")) projection.put("allowedCapabilities", rawMap.get("allowedCapabilities"));
            if (rawMap.containsKey("directoryPolicy")) projection.put("directoryPolicy", rawMap.get("directoryPolicy"));
            RawPluginSummary summary = MAPPER.convertValue(expand(projection, env), RawPluginSummary.class);
            if (summary == null || summary.id() == null || !pluginId.equals(summary.id().trim())) {
                continue;
            }
            boolean enabled = summary.enabled() == null || summary.enabled();
            Set<Capability> capabilities = summary.allowedCapabilities() == null ? Set.of()
                    : summary.allowedCapabilities().stream()
                            .map(value -> Capability.valueOf(value.trim().toUpperCase(Locale.ROOT)))
                            .collect(Collectors.toCollection(LinkedHashSet::new));
            DirectoryPolicy dp = summary.directoryPolicy() == null ? DirectoryPolicy.defaults() : summary.directoryPolicy();
            return Optional.of(new ConfiguredPluginSummary(
                    summary.id().trim(),
                    enabled,
                    Set.copyOf(capabilities),
                    dp.cron(),
                    Set.copyOf(dp.targetDomainIds())));
        }
        return Optional.empty();
    }

    public PluginRuntimeStatus runtimeStatus(String id) {
        Path target = MarketPluginDirectory.isValidIdentityPluginId(id) ? pluginsRoot.resolve(id) : null;
        DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(target, CONTRACT);
        return MarketPluginDirectory.buildRuntimeStatus(
                "identity-plugin", id, startupSnapshots.get(id), disk, IdentityPluginApi.VERSION);
    }

    /** Computes two-column startup vs live-disk runtime truth for all known identity plugin directories. */
    public List<PluginRuntimeStatus> runtimeStatuses() {
        TreeSet<String> ids = new TreeSet<>(startupSnapshots.keySet());
        for (Path sub : MarketPluginDirectory.listPluginSubdirectories(pluginsRoot)) {
            ids.add(sub.getFileName().toString());
        }
        List<PluginRuntimeStatus> result = new ArrayList<>(ids.size());
        for (String id : ids) {
            DiskSnapshot disk = MarketPluginDirectory.inspectLiveDisk(pluginsRoot.resolve(id), CONTRACT);
            result.add(MarketPluginDirectory.buildRuntimeStatus(
                    "identity-plugin", id, startupSnapshots.get(id), disk, IdentityPluginApi.VERSION));
        }
        return List.copyOf(result);
    }

    public static Path resolvePluginsDir(Environment environment) {
        String configured = System.getProperty(PROPERTY_PLUGINS_DIR);
        if (configured == null || configured.isBlank()) {
            configured = environment.getProperty(PROPERTY_PLUGINS_DIR);
        }
        if (configured == null || configured.isBlank()) {
            configured = environment.getProperty(ENV_PLUGINS_DIR);
        }
        if (configured != null && !configured.isBlank()) {
            return Path.of(configured.trim());
        }
        return Path.of(DEFAULT_PLUGINS_DIR);
    }

    private static Path resolveConfigFile(Environment environment) {
        String path = environment.getProperty(ENV_CONFIG_PATH);
        return path == null || path.isBlank() ? null : Path.of(path.trim());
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
                    plugin.settings() == null ? Map.of() : plugin.settings(),
                    plugin.upstreamCredentialTargets() == null ? List.of() : plugin.upstreamCredentialTargets()));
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
            Map<String, Object> settings, List<UpstreamCredentialTarget> upstreamCredentialTargets) {}

    private record RawPluginSummary(String id, Boolean enabled, List<String> allowedCapabilities,
            DirectoryPolicy directoryPolicy) {}

    private record RawTimeouts(Integer create, Integer password, Integer beginLogin, Integer completeLogin,
            Integer directory) {}
}
