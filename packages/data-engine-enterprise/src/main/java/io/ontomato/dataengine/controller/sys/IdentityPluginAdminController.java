package io.ontomato.dataengine.controller.sys;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.lang.Nullable;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.IdentityPluginSyncRunDao;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identityplugin.DirectorySyncEngine;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.DirectorySyncReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PluginManifest;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.SyncRunRecord;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginManifestCache;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginManifestCache.PluginState;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.sys.UserSvc;

/**
 * 超级管理员身份插件运维与目录同步控制接口（无域 superAdmin 专用）。
 * 严禁返回任何 sharedSecret、外部凭据或敏感密钥。
 */
@RestController
@Owned
@RequestMapping("/platform/identity-plugins")
public class IdentityPluginAdminController {

    private static final String SUPER_ADMIN_ONLY = "Only superAdmin can manage identity plugins!";

    public record AuthPolicyView(
            boolean autoProvision,
            Set<String> provisionDomainIds,
            Set<String> provisionRoleNames,
            Set<String> allowedDomains) {}

    public record DirectoryPolicyView(
            String cron,
            Set<String> targetDomainIds,
            boolean allowGlobalAccountDelete,
            boolean allowDomainMembershipRevoke) {}

    public record PluginAdminView(
            String id,
            boolean enabled,
            int order,
            String status,
            List<String> allowedCapabilities,
            List<String> effectiveCapabilities,
            String pluginVersion,
            Map<String, String> displayName,
            String checkedAt,
            String lastError,
            AuthPolicyView authPolicy,
            DirectoryPolicyView directoryPolicy,
            SyncRunRecord latestRun) {}

    private final IdentityPluginRegistry registry;
    private final IdentityPluginManifestCache manifestCache;
    private final DirectorySyncEngine syncEngine;
    private final IdentityPluginSyncRunDao syncRunDao;

    @Autowired
    public IdentityPluginAdminController(
            IdentityPluginRegistry registry,
            IdentityPluginManifestCache manifestCache,
            DirectorySyncEngine syncEngine,
            @Nullable IdentityPluginSyncRunDao syncRunDao) {
        this.registry = registry;
        this.manifestCache = manifestCache;
        this.syncEngine = syncEngine;
        this.syncRunDao = syncRunDao;
    }

    @GetMapping
    public ResponseEntity<R<List<PluginAdminView>>> listPlugins() {
        UserSvc.requireSuperAdmin(SUPER_ADMIN_ONLY);
        List<PluginAdminView> views = new ArrayList<>();
        for (IdentityPluginConfig plugin : registry.all()) {
            PluginState state = manifestCache.getState(plugin.id()).orElse(null);
            SyncRunRecord latest = syncRunDao == null ? null : syncRunDao.findLatestByPlugin(plugin.id()).orElse(null);
            views.add(toAdminView(plugin, state, latest));
        }
        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(R.of(List.copyOf(views)));
    }

    @PostMapping("/{pluginId}/refresh")
    public ResponseEntity<?> refreshManifest(@PathVariable("pluginId") String pluginId) {
        UserSvc.requireSuperAdmin(SUPER_ADMIN_ONLY);
        try {
            PluginState state = manifestCache.refresh(pluginId);
            IdentityPluginConfig plugin = registry.find(pluginId).orElseThrow();
            SyncRunRecord latest = syncRunDao == null ? null : syncRunDao.findLatestByPlugin(pluginId).orElse(null);
            return ResponseEntity.ok()
                    .cacheControl(CacheControl.noStore())
                    .body(R.of(toAdminView(plugin, state, latest)));
        } catch (IdentityPluginException e) {
            return errorResponse(e);
        }
    }

    @PostMapping("/{pluginId}/directory/preview")
    public ResponseEntity<?> previewDirectory(@PathVariable("pluginId") String pluginId) {
        User actor = UserSvc.requireSuperAdmin(SUPER_ADMIN_ONLY);
        try {
            DirectorySyncReport report = syncEngine.preview(pluginId, "MANUAL", actor.getLoginCode());
            return ResponseEntity.ok()
                    .cacheControl(CacheControl.noStore())
                    .body(R.of(report));
        } catch (IdentityPluginException e) {
            return errorResponse(e);
        }
    }

    @PostMapping("/{pluginId}/directory/sync")
    public ResponseEntity<?> syncDirectory(@PathVariable("pluginId") String pluginId) {
        User actor = UserSvc.requireSuperAdmin(SUPER_ADMIN_ONLY);
        try {
            DirectorySyncReport report = syncEngine.sync(pluginId, "MANUAL", actor.getLoginCode());
            return ResponseEntity.ok()
                    .cacheControl(CacheControl.noStore())
                    .body(R.of(report));
        } catch (IdentityPluginException e) {
            return errorResponse(e);
        }
    }

    @GetMapping("/{pluginId}/directory/runs")
    public ResponseEntity<?> listDirectoryRuns(
            @PathVariable("pluginId") String pluginId,
            @RequestParam(value = "limit", defaultValue = "20") int limit) {
        UserSvc.requireSuperAdmin(SUPER_ADMIN_ONLY);
        if (registry.find(pluginId).isEmpty()) {
            return errorResponse(new IdentityPluginException(404, "PLUGIN_NOT_FOUND",
                    "Identity plugin not found: " + pluginId, false));
        }
        List<SyncRunRecord> runs = syncRunDao == null ? List.of() : syncRunDao.findRecentByPlugin(pluginId, limit);
        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(R.of(runs));
    }

    private static PluginAdminView toAdminView(IdentityPluginConfig plugin, PluginState state, SyncRunRecord latestRun) {
        PluginManifest manifest = state == null ? null : state.manifest();
        List<String> allowedCaps = plugin.allowedCapabilities().stream().map(Capability::wireName).toList();
        List<String> effectiveCaps = state == null
                ? List.of()
                : state.effectiveCapabilities().stream().map(Capability::wireName).toList();
        return new PluginAdminView(
                plugin.id(),
                plugin.enabled(),
                plugin.order(),
                state == null ? "UNKNOWN" : state.status().name(),
                allowedCaps,
                effectiveCaps,
                manifest == null ? null : manifest.pluginVersion(),
                manifest == null ? Map.of() : manifest.displayName(),
                state == null || state.checkedAt() == null ? null : state.checkedAt().toString(),
                state == null ? null : state.lastError(),
                new AuthPolicyView(
                        plugin.authPolicy().autoProvision(),
                        plugin.authPolicy().provisionDomainIds(),
                        plugin.authPolicy().provisionRoleNames(),
                        plugin.authPolicy().allowedDomains()),
                new DirectoryPolicyView(
                        plugin.directoryPolicy().cron(),
                        plugin.directoryPolicy().targetDomainIds(),
                        plugin.directoryPolicy().allowGlobalAccountDelete(),
                        plugin.directoryPolicy().allowDomainMembershipRevoke()),
                latestRun);
    }

    private static ResponseEntity<Map<String, Object>> errorResponse(IdentityPluginException e) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("success", false);
        body.put("code", e.errorCode());
        body.put("message", e.getMessage());
        body.put("retryable", e.retryable());
        return ResponseEntity.status(e.httpStatus())
                .cacheControl(CacheControl.noStore())
                .body(body);
    }
}
