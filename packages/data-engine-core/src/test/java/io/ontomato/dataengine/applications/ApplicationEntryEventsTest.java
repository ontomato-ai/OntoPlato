package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ApplicationEntryEventsTest {
    @Test void frameConversationRootsUseThePlatformConversationPanelWithoutAnApplicationFrame() {
        var entry = new ApplicationPanelUse("diagnosis", "ops-diagnosis", null, "/ops/diagnosis",
            new DefaultAgentTarget("preset", null, "ops-diagnosis"), Map.of("en", "Diagnosis"),
            null, null, null, null, "frame-conversation", null, null);

        var roots = ApplicationEntryEvents.roots("operations", List.of(entry), null);

        assertEquals(List.of("builtin-product-agents-conversation"), roots.get("operations/diagnosis").panelIds());
    }

    @Test void grantableRootsExcludesDetailEntriesAndMergesDetailDependenciesIntoOwningList() {
        var list = new ApplicationPanelUse("list", "list", "panel-list", "/applications/demo/list",
            null, Map.of("en", "List"), null, Map.of("detailPath", Map.of("literal", "/applications/demo/detail")),
            null, null, null, null, true);
        var detail = new ApplicationPanelUse("detail", "detail", "panel-detail", "/applications/demo/detail",
            new DefaultAgentTarget("id", "agent-1", null), Map.of("en", "Detail"), null,
            Map.of("catalogPath", Map.of("literal", "/applications/demo/list")),
            null, null, null, null, false, "list");

        var roots = ApplicationEntryEvents.grantableRoots("demo", List.of(list, detail), "frame-demo");

        assertEquals(List.of("demo/list"), List.copyOf(roots.keySet()));
        assertFalse(roots.containsKey("demo/detail"));
        var listRoots = roots.get("demo/list");
        assertEquals(List.of("panel-list", "frame-demo", "panel-detail"), listRoots.panelIds());
        assertEquals(new ApplicationEntryEvents.BoundPanelRoot("panel-list",
            Map.of("detailPath", Map.of("literal", "/applications/demo/detail")), false), listRoots.boundPanelRoot());
        assertEquals(List.of(new ApplicationEntryEvents.BoundEntryRoot("demo/detail", "panel-detail",
            Map.of("catalogPath", Map.of("literal", "/applications/demo/list")), false)),
            listRoots.detailBoundRoots());
        assertEquals(List.of("agent-1"), listRoots.agentIds());
    }
}
