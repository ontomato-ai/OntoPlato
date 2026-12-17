package io.ontomato.dataengine.controller.sys;

import java.util.ArrayList;
import java.util.HashSet;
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
import io.ontomato.dataengine.plugins.MarketPluginDirectory.PluginRuntimeStatus;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identityplugin.DirectorySyncEngine;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.DirectorySyncReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.SyncRunRecord;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry.PluginState;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;

/** Super-admin identity plugin status and directory sync endpoints. Never return plugin settings or credentials. */
@RestController
@Owned
@RequestMapping("/platform/identity-plugins")
public class IdentityPluginAdminController {

    private static User requireSuperAdmin() {
        return UserSvc.requireSuperAdmin(GovernanceRefusals.currentCopy().get("auth.error.pluginSuperAdminRequired"));
    }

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
            String pluginDir,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            String lastError,
            AuthPolicyView authPolicy,
            DirectoryPolicyView directoryPolicy,
            SyncRunRecord latestRun,
            String artifactVersion,
            String artifactChecksum,
            String pendingStatus) {}

    private final IdentityPluginRegistry registry;
    private final DirectorySyncEngine syncEngine;
    private final IdentityPluginSyncRunDao syncRunDao;

    @Autowired
    public IdentityPluginAdminController(
            IdentityPluginRegistry registry,
            DirectorySyncEngine syncEngine,
            @Nullable IdentityPluginSyncRunDao syncRunDao) {
        this.registry = registry;
        this.syncEngine = syncEngine;
        this.syncRunDao = syncRunDao;
    }

    @GetMapping
    public ResponseEntity<R<List<PluginAdminView>>> listPlugins() {
        requireSuperAdmin();
        Map<String, PluginRuntimeStatus> runtimeById = new LinkedHashMap<>();
        for (PluginRuntimeStatus runtime : registry.runtimeStatuses()) {
            runtimeById.put(runtime.pluginId(), runtime);
        }
        Set<String> seenIds = new HashSet<>();
        List<PluginAdminView> views = new ArrayList<>();
        for (PluginState state : registry.all()) {
            seenIds.add(state.id());
            SyncRunRecord latest = syncRunDao == null ? null : syncRunDao.findLatestByPlugin(state.id()).orElse(null);
            views.add(toAdminView(state, latest, runtimeById.get(state.id())));
        }
        for (PluginRuntimeStatus runtime : runtimeById.values()) {
            if (!seenIds.contains(runtime.pluginId()) && "pending_enable".equals(runtime.pendingStatus())) {
                SyncRunRecord latest = syncRunDao == null ? null
                        : syncRunDao.findLatestByPlugin(runtime.pluginId()).orElse(null);
                views.add(toPendingEnableAdminView(runtime, latest));
            }
        }
        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(R.of(List.copyOf(views)));
    }

    @PostMapping("/{pluginId}/directory/preview")
    public ResponseEntity<?> previewDirectory(@PathVariable("pluginId") String pluginId) {
        User actor = requireSuperAdmin();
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
        User actor = requireSuperAdmin();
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
        requireSuperAdmin();
        if (!registry.contains(pluginId)) {
            return errorResponse(new IdentityPluginException(404, "PLUGIN_NOT_FOUND",
                    "Identity plugin not found: " + pluginId));
        }
        List<SyncRunRecord> runs = syncRunDao == null ? List.of() : syncRunDao.findRecentByPlugin(pluginId, limit);
        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(R.of(runs));
    }

    private static PluginAdminView toAdminView(
            PluginState state,
            SyncRunRecord latestRun,
            PluginRuntimeStatus runtime) {
        IdentityPluginConfig plugin = state.config();
        var description = state.description();
        var auth = plugin == null ? null : plugin.authPolicy();
        var directory = plugin == null ? null : plugin.directoryPolicy();
        return new PluginAdminView(state.id(), plugin != null && plugin.enabled(), plugin == null ? 0 : plugin.order(),
                state.status().name(),
                plugin == null ? List.of() : plugin.allowedCapabilities().stream().map(Capability::wireName).toList(),
                state.effectiveCapabilities().stream().map(Capability::wireName).toList(),
                description == null ? null : description.pluginVersion(),
                description == null ? Map.of() : description.displayName(),
                state.id(), state.jarName(), state.declaredApiVersion(), state.expectedApiVersion(), state.reason(),
                auth == null ? null : new AuthPolicyView(auth.autoProvision(), auth.provisionDomainIds(),
                        auth.provisionRoleNames(), auth.allowedDomains()),
                directory == null ? null : new DirectoryPolicyView(directory.cron(), directory.targetDomainIds(),
                        directory.allowGlobalAccountDelete(), directory.allowDomainMembershipRevoke()),
                latestRun,
                runtime == null ? null : (runtime.loadedVersion() != null ? runtime.loadedVersion() : runtime.diskVersion()),
                runtime == null ? null : (runtime.loadedChecksum() != null ? runtime.loadedChecksum() : runtime.diskChecksum()),
                runtime == null ? null : runtime.pendingStatus());
    }

    private static PluginAdminView toPendingEnableAdminView(
            PluginRuntimeStatus runtime,
            SyncRunRecord latestRun) {
        return new PluginAdminView(
                runtime.pluginId(),
                false,
                0,
                "NOT_FOUND",
                List.of(),
                List.of(),
                null,
                Map.of(),
                runtime.pluginId(),
                runtime.jarName(),
                runtime.declaredApiVersion(),
                runtime.expectedApiVersion(),
                runtime.failureReason(),
                null,
                null,
                latestRun,
                runtime.diskVersion(),
                runtime.diskChecksum(),
                runtime.pendingStatus());
    }

    private static ResponseEntity<Map<String, Object>> errorResponse(IdentityPluginException e) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("success", false);
        body.put("code", e.errorCode());
        body.put("message", e.operatorReason());
        return ResponseEntity.status(e.getStatusCode())
                .cacheControl(CacheControl.noStore())
                .body(body);
    }
}
