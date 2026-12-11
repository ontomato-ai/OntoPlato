package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalog.ApplicationEntries;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import io.ontomato.dataengine.service.BuiltinProductIds;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

class GovernedEntryDependenciesTest {
    @Test
    void registeredEntryStillReturnsDependenciesWhenItsPanelReferencesARetiredProjection() throws Exception {
        var json = new ObjectMapper();
        var store = mock(GovernedProductStore.class);
        var applications = mock(ApplicationCatalog.class);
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
        var service = new GovernedEntryDependencies(applications, store,
                new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of())), json);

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
        var domain = fixture.required("domainId").asText();
        var builtinItems = new ArrayList<BuiltinProductCatalog.Item>();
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
        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, builtinItems));
        var service = new GovernedEntryDependencies(applications, store, builtins, json);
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
}
