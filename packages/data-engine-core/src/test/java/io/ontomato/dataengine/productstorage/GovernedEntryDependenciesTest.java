package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalog.ApplicationEntries;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import io.ontomato.dataengine.applications.DefaultAgentTarget;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.BuiltinProductIds;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class GovernedEntryDependenciesTest {
    @Test
    void registeredEntryStillReturnsDependenciesWhenItsPanelReferencesARetiredProjection() throws Exception {
        var json = new ObjectMapper();
        var store = mock(GovernedProductStore.class);
        var applications = mock(ApplicationCatalog.class);
        var platformPackages = mock(PlatformComponentPackageStore.class);
        var actions = mock(ActionDao.class);
        var metrics = mock(MetricViewDao.class);
        var functions = mock(FunctionDao.class);
        var workflows = mock(WorkflowDao.class);
        var panel = json.readTree("""
                {"manifest":{"state":{},"members":{
                  "retired":{"target":{"projectionId":"builtin-product-retired-form"}},
                  "summary":{"target":{"projectionId":"summary"}}
                }}}
                """);
        var summary = json.readTree("""
                {"componentId":"@ontomato/sdk:ObjectSummary"}
                """);
        when(store.find(new Key("d", Kind.PANEL, "panel"), true, false)).thenReturn(
                new StoredRecord("d", Kind.PANEL, "panel", "owner", "Panel", "ACTIVE", 1,
                        null, null, null, panel, List.of()));
        when(store.find(new Key("d", Kind.PROJECTION, "summary"), true, false)).thenReturn(
                new StoredRecord("d", Kind.PROJECTION, "summary", "owner", "Summary", "ACTIVE", 1,
                        null, null, null, summary, List.of()));
        var app = JSONObject.of("id", "custom", "entry", JSONObject.of("renderer", "panels"),
                "panelSettings", JSONObject.of("framePanelId", "panel"));
        var use = new ApplicationPanelUse("home", "custom-home", "panel", "/applications/custom/home", null, null);
        when(applications.entriesInDomain("d")).thenReturn(List.of(new ApplicationEntries(app, List.of(use))));
        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:ObjectSummary", "ObjectSummary",
                        null, List.of(), null))));
        var service = new GovernedEntryDependencies(applications, store, builtins, platformPackages,
                actions, metrics, functions, workflows, json);

        var entry = service.readRegistered("d", Set.of("custom/home")).getFirst();

        assertEquals("custom/home", entry.entryKey());
        assertEquals(List.of(
                new GovernedEntryDependencies.Dependency("COMPONENT", "@ontomato/sdk:ObjectSummary", "USE"),
                new GovernedEntryDependencies.Dependency("PANEL", "panel", "USE"),
                new GovernedEntryDependencies.Dependency("PROJECTION", "builtin-product-retired-form", "USE", null, true),
                new GovernedEntryDependencies.Dependency("PROJECTION", "summary", "USE")), entry.dependencies());
    }

    @Test
    void readsDependenciesAndResolvesPresetAgentsToStoredIds() throws Exception {
        var json = new ObjectMapper();
        var fixture = json.readTree(Path.of("../../scripts/workbench/fixtures/entry-dependencies.json").toFile());
        var store = mock(GovernedProductStore.class);
        var applications = mock(ApplicationCatalog.class);
        var platformPackages = mock(PlatformComponentPackageStore.class);
        var actions = mock(ActionDao.class);
        var metrics = mock(MetricViewDao.class);
        var functions = mock(FunctionDao.class);
        var workflows = mock(WorkflowDao.class);
        var domain = fixture.required("domainId").asText();
        var builtinItems = new ArrayList<BuiltinProductCatalog.Item>();
        builtinItems.add(new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:MetricCard", "MetricCard",
                null, List.of(), null));
        builtinItems.add(new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:ObjectList", "ObjectList",
                null, List.of(), null));
        for (var item : fixture.required("definitions")) {
            var kind = Kind.valueOf(item.required("kind").asText());
            var id = item.required("id").asText();
            var definition = item.required("definition");
            if (BuiltinProductIds.isReserved(id)) {
                builtinItems.add(new BuiltinProductCatalog.Item(kind, id, definition.required("name").asText(),
                        false, List.of(), definition));
            } else {
                var row = new StoredRecord(domain, kind, id, "owner", definition.required("name").asText(), "ACTIVE",
                        1, null, null, null, definition, List.of());
                when(store.find(new Key(domain, kind, id), true, false)).thenReturn(row);
            }
        }
        var preset = new StoredRecord(domain, Kind.AGENT, "preset-agent-regular", null, "Regular", "ACTIVE",
                1, null, null, null, json.createObjectNode().put("kind", "regular"), List.of());
        when(store.presetAgents(domain, List.of("regular"))).thenReturn(List.of(preset));
        when(store.byIds(eq(domain), eq(Kind.AGENT), any(), eq(false), eq(false))).thenAnswer(call -> {
            List<String> requested = call.getArgument(2);
            return requested.stream().map(id -> new StoredRecord(domain, Kind.AGENT, id, "owner", id, "ACTIVE",
                    1, null, null, null, null, null)).toList();
        });
        when(actions.definitionDirectoryEntries(eq(domain), any())).thenAnswer(call -> {
            Set<String> requested = call.getArgument(1);
            return requested.stream().map(id -> action(id, Action.STATUS_PUBLISHED)).toList();
        });
        when(metrics.definitionDirectoryEntries(eq(domain), any())).thenAnswer(call -> {
            Set<String> requested = call.getArgument(1);
            return requested.stream().map(GovernedEntryDependenciesTest::metric).toList();
        });
        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, builtinItems));
        var service = new GovernedEntryDependencies(applications, store, builtins, platformPackages,
                actions, metrics, functions, workflows, json);
        var entries = fixture.required("entries");
        var uses = new ArrayList<ApplicationPanelUse>();
        for (var entry : entries) uses.add(json.treeToValue(entry.required("use"), ApplicationPanelUse.class));
        var application = JSON.parseObject(fixture.required("application").toString());
        when(applications.entriesInDomain(domain)).thenReturn(List.of(new ApplicationEntries(application, uses)));

        for (var entry : entries) {
            var key = application.getString("id") + "/" + entry.required("use").required("id").asText();
            var result = service.read(domain, key).getFirst();
            assertEquals(key, result.entryKey());
            var expected = entry.required("expected").deepCopy();
            for (var dependency : expected) {
                if ("preset:regular".equals(dependency.required("objectKey").asText())) {
                    ((com.fasterxml.jackson.databind.node.ObjectNode) dependency)
                            .put("objectKey", "preset-agent-regular").put("presetKind", "regular");
                }
            }
            assertEquals(expected, json.valueToTree(result.dependencies()), key);
        }

        when(store.presetAgents(domain, List.of("regular"))).thenReturn(List.of());
        var missing = service.read(domain, application.getString("id") + "/default").getFirst()
                .dependencies().stream().filter(GovernedEntryDependencies.Dependency::missingTarget).toList();
        assertEquals(List.of(new GovernedEntryDependencies.Dependency(
                "AGENT", "preset:regular", "USE", "regular", true)), missing);
    }

    @Test
    void marksMissingOrUngrantableActionsMetricsAgentsAndComponentsAsMissingTarget() throws Exception {
        var json = new ObjectMapper();
        var store = mock(GovernedProductStore.class);
        var applications = mock(ApplicationCatalog.class);
        var platformPackages = mock(PlatformComponentPackageStore.class);
        var actions = mock(ActionDao.class);
        var metrics = mock(MetricViewDao.class);
        var functions = mock(FunctionDao.class);
        var workflows = mock(WorkflowDao.class);

        var panel = json.readTree("""
                {"manifest":{
                  "state":{},
                  "components":{
                    "removedPlatform":"@acme/proof:RemovedCard",
                    "installedPlatform":"@acme/proof:InstalledCard",
                    "removedDomainPkg":"domain-package:@acme/local:RemovedWidget",
                    "installedDomainPkg":"domain-package:@acme/local:InstalledWidget",
                    "installedDomain":"domain-component:live-badge"
                  },
                  "members":{
                    "actionsAndAgents":{"target":{"projectionId":"proj-actions"}},
                    "liveMetric":{"target":{"projectionId":"proj-live-metric"}},
                    "deletedMetric":{"target":{"projectionId":"proj-deleted-metric"}}
                  }
                }}
                """);
        var projActions = json.readTree("""
                {
                  "componentId":"@ontomato/sdk:ObjectList",
                  "conversationEntry":{"target":{"kind":"id","id":"deleted-agent"}},
                  "config":{"rowActions":{"items":[
                    {"kind":"conversation","target":{"kind":"id","id":"live-agent"}},
                    {"kind":"conversation","target":{"kind":"id","id":"dd3b91b9-9214-4aa6-9937-fb07fd37b232"}}
                  ]}},
                  "operations":{
                    "published":{"operation":{"kind":"Action","id":"action-published"}},
                    "deleted":{"operation":{"kind":"Action","id":"action-deleted"}},
                    "pending":{"operation":{"kind":"Action","id":"action-pending"}},
                    "unused":{"operation":{"kind":"Action","id":"action-unused"}}
                  }
                }
                """);
        var projLiveMetric = json.readTree("""
                {"componentId":"@ontomato/sdk:MetricCard","metricId":"metric-live"}
                """);
        var projDeletedMetric = json.readTree("""
                {"componentId":"@ontomato/sdk:MetricCard","metricId":"metric-deleted"}
                """);

        when(store.find(new Key("d", Kind.PANEL, "panel-main"), true, false)).thenReturn(
                new StoredRecord("d", Kind.PANEL, "panel-main", "owner", "Main", "ACTIVE", 1,
                        null, null, null, panel, List.of()));
        when(store.find(new Key("d", Kind.PROJECTION, "proj-actions"), true, false)).thenReturn(
                new StoredRecord("d", Kind.PROJECTION, "proj-actions", "owner", "Actions", "ACTIVE", 1,
                        null, null, null, projActions, List.of()));
        when(store.find(new Key("d", Kind.PROJECTION, "proj-live-metric"), true, false)).thenReturn(
                new StoredRecord("d", Kind.PROJECTION, "proj-live-metric", "owner", "Live Metric", "ACTIVE", 1,
                        null, null, null, projLiveMetric, List.of()));
        when(store.find(new Key("d", Kind.PROJECTION, "proj-deleted-metric"), true, false)).thenReturn(
                new StoredRecord("d", Kind.PROJECTION, "proj-deleted-metric", "owner", "Deleted Metric", "ACTIVE", 1,
                        null, null, null, projDeletedMetric, List.of()));

        // live-agent and RETRIEVER exist in domain agent storage (ordinary definitions); deleted-agent is absent.
        when(store.byIds(eq("d"), eq(Kind.AGENT), any(), eq(false), eq(false))).thenReturn(List.of(
                new StoredRecord("d", Kind.AGENT, "live-agent", "owner", "Live Agent", "ACTIVE", 1,
                        null, null, null, null, null),
                new StoredRecord("d", Kind.AGENT, OntologyAgentStore.RETRIEVER, null, "Data retrieval", "ACTIVE", 1,
                        null, null, null, null, null)));

        // Domain component storage has installedDomainPkg and installedDomain; removedDomainPkg is uninstalled.
        when(store.byIds(eq("d"), eq(Kind.COMPONENT), any(), eq(false), eq(false))).thenReturn(List.of(
                new StoredRecord("d", Kind.COMPONENT, "domain-package:@acme/local:InstalledWidget", "owner",
                        "@acme/local:InstalledWidget", "ACTIVE", 1, null, null, null, null, null),
                new StoredRecord("d", Kind.COMPONENT, "domain-component:live-badge", "owner",
                        "Live Badge", "ACTIVE", 1, null, null, null, null, null)));
        // Platform component package registry has InstalledCard; RemovedCard was uninstalled.
        when(platformPackages.findExistingComponentIds(any())).thenAnswer(call -> {
            java.util.Collection<String> requested = call.getArgument(0);
            return requested.contains("@acme/proof:InstalledCard")
                    ? Set.of("@acme/proof:InstalledCard") : Set.<String>of();
        });

        // Actions: published is grantable; pending and unused exist in DB but are not published; deleted is absent.
        when(actions.definitionDirectoryEntries(eq("d"), any())).thenReturn(List.of(
                action("action-published", Action.STATUS_PUBLISHED),
                action("action-pending", Action.STATUS_PENDING_REVIEW),
                action("action-unused", Action.STATUS_UNUSED)));

        // Metrics: metric-live exists; metric-deleted is absent.
        when(metrics.definitionDirectoryEntries(eq("d"), any())).thenReturn(List.of(metric("metric-live")));

        var app = JSONObject.of("id", "ops", "entry", JSONObject.of("renderer", "panels"),
                "panelSettings", JSONObject.of("framePanelId", "panel-main"));
        var use = new ApplicationPanelUse("home", "ops-home", "panel-main", "/applications/ops/home", null, null);
        when(applications.entriesInDomain("d")).thenReturn(List.of(new ApplicationEntries(app, List.of(use))));

        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:ObjectList", "ObjectList",
                        null, List.of(), null),
                new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:MetricCard", "MetricCard",
                        null, List.of(), null))));
        var service = new GovernedEntryDependencies(applications, store, builtins, platformPackages,
                actions, metrics, functions, workflows, json);

        var deps = service.readRegistered("d", Set.of("ops/home")).getFirst().dependencies();
        var missing = deps.stream().filter(GovernedEntryDependencies.Dependency::missingTarget).toList();
        var available = deps.stream().filter(dep -> !dep.missingTarget()).toList();

        assertEquals(List.of(
                new GovernedEntryDependencies.Dependency("ACTION", "action-deleted", "EXECUTE", null, true),
                new GovernedEntryDependencies.Dependency("ACTION", "action-pending", "EXECUTE", null, true),
                new GovernedEntryDependencies.Dependency("ACTION", "action-unused", "EXECUTE", null, true),
                new GovernedEntryDependencies.Dependency("AGENT", "deleted-agent", "USE", null, true),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@acme/proof:RemovedCard", "USE", null, true),
                new GovernedEntryDependencies.Dependency("COMPONENT", "domain-package:@acme/local:RemovedWidget", "USE", null, true),
                new GovernedEntryDependencies.Dependency("METRIC", "metric-deleted", "USE", null, true)), missing);

        assertEquals(List.of(
                new GovernedEntryDependencies.Dependency("ACTION", "action-published", "EXECUTE"),
                new GovernedEntryDependencies.Dependency("AGENT", OntologyAgentStore.RETRIEVER, "USE"),
                new GovernedEntryDependencies.Dependency("AGENT", "live-agent", "USE"),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@acme/proof:InstalledCard", "USE"),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@ontomato/sdk:MetricCard", "USE"),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@ontomato/sdk:ObjectList", "USE"),
                new GovernedEntryDependencies.Dependency("COMPONENT", "domain-component:live-badge", "USE"),
                new GovernedEntryDependencies.Dependency("COMPONENT", "domain-package:@acme/local:InstalledWidget", "USE"),
                new GovernedEntryDependencies.Dependency("METRIC", "metric-live", "USE"),
                new GovernedEntryDependencies.Dependency("PANEL", "panel-main", "USE"),
                new GovernedEntryDependencies.Dependency("PROJECTION", "proj-actions", "USE"),
                new GovernedEntryDependencies.Dependency("PROJECTION", "proj-deleted-metric", "USE"),
                new GovernedEntryDependencies.Dependency("PROJECTION", "proj-live-metric", "USE")), available);
    }

    @Test
    void readBuiltinEntriesRecognizesSdkAndInstalledPlatformComponentsWhileMarkingMissingOnes() throws Exception {
        var json = new ObjectMapper();
        var store = mock(GovernedProductStore.class);
        var applications = mock(ApplicationCatalog.class);
        var platformPackages = mock(PlatformComponentPackageStore.class);
        var panel = json.readTree("""
                {"manifest":{
                  "state":{},
                  "components":{
                    "known":"@ontomato/sdk:ObjectList",
                    "installedPlatform":"@acme/shared:Card",
                    "uninstalledPlatform":"@acme/shared:RemovedCard",
                    "missing":"@ontomato/sdk:RetiredWidget"
                  },
                  "members":{}
                }}
                """);
        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(Kind.PANEL, "builtin-product-home", "Home", false, List.of(), panel),
                new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:ObjectList", "ObjectList",
                        null, List.of(), null))));
        when(platformPackages.findExistingComponentIds(any())).thenAnswer(call -> {
            java.util.Collection<String> requested = call.getArgument(0);
            return requested.contains("@acme/shared:Card") ? Set.of("@acme/shared:Card") : Set.<String>of();
        });
        var app = JSONObject.of("id", "home", "entry", JSONObject.of("renderer", "panels"),
                "panelSettings", JSONObject.of("framePanelId", "builtin-product-home"));
        var use = new ApplicationPanelUse("index", "home-index", "builtin-product-home", "/applications/home/index",
                new DefaultAgentTarget("preset", null, "regular"), Map.of("en", "Home"));
        when(applications.entriesInDomain(null)).thenReturn(List.of(new ApplicationEntries(app, List.of(use))));

        var service = new GovernedEntryDependencies(applications, store, builtins, platformPackages,
                mock(ActionDao.class), mock(MetricViewDao.class), mock(FunctionDao.class), mock(WorkflowDao.class), json);

        var deps = service.readBuiltinEntries().getFirst().dependencies();
        assertEquals(List.of(
                new GovernedEntryDependencies.Dependency("AGENT", "preset:regular", "USE", "regular", false),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@acme/shared:Card", "USE"),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@acme/shared:RemovedCard", "USE", null, true),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@ontomato/sdk:ObjectList", "USE"),
                new GovernedEntryDependencies.Dependency("COMPONENT", "@ontomato/sdk:RetiredWidget", "USE", null, true),
                new GovernedEntryDependencies.Dependency("PANEL", "builtin-product-home", "USE")), deps);
    }

    private static Action action(String id, String status) {
        var action = new Action();
        action.setId(id);
        action.setName(id);
        action.setStatus(status);
        return action;
    }

    private static MetricView metric(String id) {
        var metric = new MetricView();
        metric.setId(id);
        metric.setName(id);
        return metric;
    }
}
