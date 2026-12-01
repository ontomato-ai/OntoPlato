package io.ontomato.dataengine.service.identityplugin;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PluginManifest;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PublicProvidersView;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PublicRedirectProvider;
import lombok.extern.slf4j.Slf4j;

/**
 * 身份插件自述（/v1/manifest）运行期缓存与登录页公开提供者投影。
 * 任一插件不可达或版本不兼容均优雅降级，不阻塞启动、登录页渲染或本地登录。
 */
@Slf4j
@Component
public class IdentityPluginManifestCache {

    public static final Duration DEFAULT_TTL = Duration.ofSeconds(60);

    public enum HealthStatus {
        READY,
        UNAVAILABLE,
        INCOMPATIBLE,
        DISABLED
    }

    public record PluginState(
            String id,
            HealthStatus status,
            PluginManifest manifest,
            Set<Capability> effectiveCapabilities,
            Instant checkedAt,
            String lastError) {

        public boolean isReadyFor(Capability capability) {
            return status == HealthStatus.READY && effectiveCapabilities.contains(capability);
        }
    }

    private final IdentityPluginRegistry registry;
    private final IdentityPluginHttpClient client;
    private final Clock clock;
    private final Duration ttl;
    private final ConcurrentHashMap<String, PluginState> states = new ConcurrentHashMap<>();

    @Autowired
    public IdentityPluginManifestCache(IdentityPluginRegistry registry, IdentityPluginHttpClient client) {
        this(registry, client, Clock.systemUTC(), DEFAULT_TTL);
    }

    public IdentityPluginManifestCache(IdentityPluginRegistry registry, IdentityPluginHttpClient client,
            Clock clock, Duration ttl) {
        this.registry = registry;
        this.client = client;
        this.clock = clock;
        this.ttl = ttl;
    }

    /** 登录页公开展示元数据：只含是否有账密插件与已就绪跳转插件列表，零密钥、零内网地址。 */
    public PublicProvidersView publicProviders() {
        boolean hasPasswordPlugin = false;
        List<PublicRedirectProvider> redirects = new ArrayList<>();
        String basePath = registry.publicBasePath();
        for (IdentityPluginConfig plugin : registry.enabled()) {
            PluginState state = getOrFetch(plugin);
            if (state.status() != HealthStatus.READY || state.manifest() == null) {
                continue;
            }
            if (state.effectiveCapabilities().contains(Capability.PASSWORD)) {
                hasPasswordPlugin = true;
            }
            if (state.effectiveCapabilities().contains(Capability.REDIRECT) && state.manifest().redirect() != null) {
                var red = state.manifest().redirect();
                String entryUrl = basePath + "/identity-plugins/" + plugin.id() + red.entryPath();
                redirects.add(new PublicRedirectProvider(
                        plugin.id(),
                        state.manifest().displayName(),
                        red.buttonLabel(),
                        state.manifest().icon(),
                        entryUrl,
                        red.supportsRedirectParam()));
            }
        }
        return new PublicProvidersView(hasPasswordPlugin, List.copyOf(redirects));
    }

    public Optional<PluginState> getState(String pluginId) {
        return registry.find(pluginId).map(this::getOrFetch);
    }

    public List<PluginState> listAllStates() {
        List<PluginState> results = new ArrayList<>();
        for (IdentityPluginConfig plugin : registry.all()) {
            results.add(getOrFetch(plugin));
        }
        return List.copyOf(results);
    }

    public PluginState refresh(String pluginId) {
        IdentityPluginConfig plugin = registry.find(pluginId)
                .orElseThrow(() -> new IdentityPluginException(404, "PLUGIN_NOT_FOUND",
                        "Identity plugin not found: " + pluginId, false));
        return fetchAndStore(plugin);
    }

    public List<PluginState> refreshAll() {
        List<PluginState> results = new ArrayList<>();
        for (IdentityPluginConfig plugin : registry.all()) {
            results.add(fetchAndStore(plugin));
        }
        return List.copyOf(results);
    }

    private PluginState getOrFetch(IdentityPluginConfig plugin) {
        if (!plugin.enabled()) {
            return new PluginState(plugin.id(), HealthStatus.DISABLED, null, Set.of(), clock.instant(), null);
        }
        PluginState cached = states.get(plugin.id());
        Instant now = clock.instant();
        if (cached != null && Duration.between(cached.checkedAt(), now).compareTo(ttl) < 0) {
            return cached;
        }
        return fetchAndStore(plugin);
    }

    private PluginState fetchAndStore(IdentityPluginConfig plugin) {
        Instant now = clock.instant();
        if (!plugin.enabled()) {
            PluginState state = new PluginState(plugin.id(), HealthStatus.DISABLED, null, Set.of(), now, null);
            states.put(plugin.id(), state);
            return state;
        }
        try {
            PluginManifest manifest = client.fetchManifest(plugin);
            Set<Capability> effective = new LinkedHashSet<>();
            for (Capability cap : manifest.capabilities()) {
                if (plugin.allowedCapabilities().contains(cap)) {
                    effective.add(cap);
                }
            }
            PluginState state = new PluginState(
                    plugin.id(),
                    HealthStatus.READY,
                    manifest,
                    Collections.unmodifiableSet(effective),
                    now,
                    null);
            states.put(plugin.id(), state);
            return state;
        } catch (IdentityPluginException e) {
            HealthStatus status = "CONTRACT_INCOMPATIBLE".equals(e.errorCode())
                    ? HealthStatus.INCOMPATIBLE
                    : HealthStatus.UNAVAILABLE;
            log.warn("Identity plugin [{}] manifest check failed ({}): {}", plugin.id(), status, e.getMessage());
            PluginState state = new PluginState(plugin.id(), status, null, Set.of(), now, e.getMessage());
            states.put(plugin.id(), state);
            return state;
        } catch (RuntimeException e) {
            log.warn("Identity plugin [{}] manifest check raised unexpected error: {}", plugin.id(), e.getMessage());
            PluginState state = new PluginState(plugin.id(), HealthStatus.UNAVAILABLE, null, Set.of(), now, e.getMessage());
            states.put(plugin.id(), state);
            return state;
        }
    }
}
